"""
Серверная обработка видео для рилсов (ffmpeg).

Что делает конвейер для каждого загруженного рилса:
  1. Обрезает видео по выбранному пользователем отрезку (trim).
  2. Сжимает в веб-формат: H.264 + AAC, короткая сторона 720px,
     CRF 26, faststart — файл весит в разы меньше исходника.
  3. Генерирует обложку (thumbnail) из выбранного пользователем кадра.
  4. Читает метаданные (длительность, ширина, высота).
  5. По желанию удаляет исходный (тяжёлый) файл, оставляя только сжатый.

Обработка запускается в фоновом потоке сразу после ответа на запрос
загрузки, поэтому пользователь не ждёт ffmpeg. Для одного VPS без
Celery/RQ этого достаточно; при росте нагрузки функцию process_reel
можно вызывать из любой очереди задач без изменений.

Настройки (все необязательные, указываются в settings.py):
  REELS_FFMPEG_BIN       — путь к ffmpeg  (по умолчанию 'ffmpeg')
  REELS_FFPROBE_BIN      — путь к ffprobe (по умолчанию 'ffprobe')
  REELS_MAX_DURATION     — максимальная длительность рилса, сек (по умолчанию 180)
  REELS_TARGET_SHORT_SIDE— короткая сторона сжатого видео (по умолчанию 720)
  REELS_CRF              — качество x264, меньше = лучше/тяжелее (по умолчанию 26)
  REELS_KEEP_ORIGINAL    — хранить ли исходник после сжатия (по умолчанию False)
"""

import logging
import os
import shutil
import subprocess
import tempfile
import threading

from django.conf import settings
from django.core.files.base import ContentFile
from django.db import close_old_connections

logger = logging.getLogger('socialmedia.reels')


# ---------------------------------------------------------------------------
# Конфигурация
# ---------------------------------------------------------------------------
def _ffmpeg_bin():
    return getattr(settings, 'REELS_FFMPEG_BIN', 'ffmpeg')


def _ffprobe_bin():
    return getattr(settings, 'REELS_FFPROBE_BIN', 'ffprobe')


def max_duration():
    return float(getattr(settings, 'REELS_MAX_DURATION', 180))


def _short_side():
    return int(getattr(settings, 'REELS_TARGET_SHORT_SIDE', 720))


def _crf():
    return str(getattr(settings, 'REELS_CRF', 26))


def _keep_original():
    return bool(getattr(settings, 'REELS_KEEP_ORIGINAL', False))


def ffmpeg_available():
    """Есть ли ffmpeg/ffprobe в системе."""
    return shutil.which(_ffmpeg_bin()) is not None and shutil.which(_ffprobe_bin()) is not None


# ---------------------------------------------------------------------------
# ffprobe
# ---------------------------------------------------------------------------
def probe_video(path):
    """Вернуть {'duration': float, 'width': int, 'height': int} или None."""
    try:
        result = subprocess.run(
            [
                _ffprobe_bin(), '-v', 'error',
                '-select_streams', 'v:0',
                '-show_entries', 'stream=width,height:format=duration',
                '-of', 'default=noprint_wrappers=1',
                path,
            ],
            capture_output=True, text=True, timeout=30,
        )
        info = {'duration': 0.0, 'width': 0, 'height': 0}
        for line in result.stdout.splitlines():
            if '=' not in line:
                continue
            key, _, value = line.partition('=')
            key, value = key.strip(), value.strip()
            try:
                if key == 'duration':
                    info['duration'] = float(value)
                elif key == 'width':
                    info['width'] = int(value)
                elif key == 'height':
                    info['height'] = int(value)
            except ValueError:
                continue
        return info
    except Exception:
        logger.exception('ffprobe failed for %s', path)
        return None


def has_audio(path):
    """Есть ли в файле аудиодорожка."""
    try:
        result = subprocess.run(
            [
                _ffprobe_bin(), '-v', 'error',
                '-select_streams', 'a',
                '-show_entries', 'stream=codec_type',
                '-of', 'csv=p=0',
                path,
            ],
            capture_output=True, text=True, timeout=30,
        )
        return 'audio' in (result.stdout or '')
    except Exception:
        return False


# Пресеты фильтров: имя -> цепочка ffmpeg-фильтров.
FILTER_PRESETS = {
    'none': '',
    'bw': 'hue=s=0',
    'sepia': 'colorchannelmixer=.393:.769:.189:0:.349:.686:.168:0:.272:.534:.131',
    'vivid': 'eq=contrast=1.12:saturation=1.35',
    'warm': 'colorbalance=rs=.12:gs=.02:bs=-.12:rm=.08:bm=-.08',
    'cool': 'colorbalance=rs=-.12:bs=.12:rm=-.06:bm=.08',
    'vintage': 'curves=vintage,eq=saturation=.85',
}


# ---------------------------------------------------------------------------
# Основной конвейер
# ---------------------------------------------------------------------------
def process_reel(reel_id):
    """
    Полная обработка одного рилса. Безопасно вызывать из потока,
    Celery-задачи или management-команды.
    """
    close_old_connections()
    # Импорт внутри функции, чтобы модуль можно было импортировать
    # до полной инициализации приложений Django.
    from .models import Reel

    try:
        reel = Reel.objects.get(id=reel_id)
    except Reel.DoesNotExist:
        logger.warning('process_reel: рилс %s не найден', reel_id)
        return

    options = reel.overlay_data if isinstance(reel.overlay_data, dict) else {}

    try:
        _process(reel, options)
        logger.info('Рилс %s обработан успешно', reel.id)
    except Exception as exc:
        logger.exception('Ошибка обработки рилса %s', reel.id)
        _mark_failed(reel, str(exc))
    finally:
        close_old_connections()


def _mark_failed(reel, message):
    data = reel.overlay_data if isinstance(reel.overlay_data, dict) else {}
    data['processing_failed'] = True
    data['processing_error'] = message[:500]
    reel.overlay_data = data
    reel.is_processed = False
    reel.save(update_fields=['overlay_data', 'is_processed', 'updated_at'])


def _process(reel, options):
    src_path = reel.video.path

    if not os.path.exists(src_path):
        raise RuntimeError('Исходный файл не найден: %s' % src_path)

    if not ffmpeg_available():
        # Запасной вариант для окружений без ffmpeg: публикуем оригинал
        # как есть, чтобы функциональность не ломалась.
        logger.warning('ffmpeg не найден — рилс %s публикуется без сжатия', reel.id)
        info = {'duration': 0.0, 'width': 0, 'height': 0}
        reel.duration = info['duration']
        reel.is_processed = True
        reel.save(update_fields=['duration', 'is_processed', 'updated_at'])
        return

    info = probe_video(src_path) or {'duration': 0.0, 'width': 0, 'height': 0}
    source_duration = info['duration']

    # --- Отрезок обрезки, выбранный в редакторе -------------------------
    trim_start = _to_float(options.get('trim_start'), 0.0)
    trim_end = _to_float(options.get('trim_end'), source_duration or max_duration())

    trim_start = max(0.0, trim_start)
    if source_duration > 0:
        trim_end = min(trim_end, source_duration)
    if trim_end <= trim_start:
        trim_start, trim_end = 0.0, source_duration or max_duration()
    # Жёсткий предел длительности.
    if trim_end - trim_start > max_duration():
        trim_end = trim_start + max_duration()

    mute_audio = bool(options.get('mute_audio'))

    # --- Параметры монтажа из редактора ----------------------------------
    speed = _to_float(options.get('speed'), 1.0)
    if not (0.5 <= speed <= 2.0):
        speed = 1.0

    rotate = str(options.get('rotate') or '0')
    flip_h = bool(options.get('flip_h'))
    volume = min(max(_to_float(options.get('volume'), 1.0), 0.0), 2.0)

    fopts = options.get('filters') if isinstance(options.get('filters'), dict) else {}
    preset_chain = FILTER_PRESETS.get(fopts.get('preset') or 'none', '')
    f_brightness = min(max(_to_float(fopts.get('brightness'), 0.0), -0.5), 0.5)
    f_contrast = min(max(_to_float(fopts.get('contrast'), 1.0), 0.5), 1.6)
    f_saturation = min(max(_to_float(fopts.get('saturation'), 1.0), 0.0), 2.0)

    # Слои-наложения (полнокадровые PNG, позиция запечена на клиенте).
    overlays = list(reel.overlay_images.order_by('z_index'))

    trim_len = max(trim_end - trim_start, 0.1)
    audio_present = not mute_audio and has_audio(src_path)

    tmp_dir = tempfile.mkdtemp(prefix='reel_')
    try:
        out_path = os.path.join(tmp_dir, 'compressed.mp4')
        thumb_path = os.path.join(tmp_dir, 'cover.jpg')

        # --- Видео-цепочка ------------------------------------------------
        side = _short_side()
        vchain = []
        if speed != 1.0:
            vchain.append('setpts=PTS/%.4f' % speed)
        if rotate == '90':
            vchain.append('transpose=1')
        elif rotate == '270':
            vchain.append('transpose=2')
        elif rotate == '180':
            vchain.append('hflip')
            vchain.append('vflip')
        if flip_h:
            vchain.append('hflip')
        if preset_chain:
            vchain.append(preset_chain)
        if f_brightness != 0.0 or f_contrast != 1.0 or f_saturation != 1.0:
            vchain.append(
                'eq=brightness=%.3f:contrast=%.3f:saturation=%.3f'
                % (f_brightness, f_contrast, f_saturation)
            )
        vchain.append(
            "scale='if(gt(iw,ih),-2,{s})':'if(gt(iw,ih),{s},-2)'".format(s=side)
        )
        vchain.append('fps=30')
        vchain.append('format=yuv420p')

        parts = ['[0:v]%s[vbase]' % ','.join(vchain)]
        last = 'vbase'
        for i, ov in enumerate(overlays):
            # Времена слоёв приходят в координатах исходника —
            # переводим в координаты обрезанного и ускоренного файла.
            ov_start = max(0.0, (_to_float(ov.start_time, 0.0) - trim_start)) / speed
            if ov.end_time is None:
                ov_end = trim_len / speed
            else:
                ov_end = max(0.0, (_to_float(ov.end_time, trim_end) - trim_start)) / speed
            ov_end = max(ov_end, ov_start + 0.05)
            parts.append(
                '[%d:v][%s]scale2ref=w=iw:h=ih[ov%d][b%d]' % (i + 1, last, i, i)
            )
            parts.append(
                "[b%d][ov%d]overlay=0:0:enable='between(t,%.3f,%.3f)'[v%d]"
                % (i, i, ov_start, ov_end, i)
            )
            last = 'v%d' % i

        filter_complex = ';'.join(parts)

        cmd = [
            _ffmpeg_bin(), '-y',
            '-ss', '%.3f' % trim_start,
            '-t', '%.3f' % trim_len,
            '-i', src_path,
        ]
        for ov in overlays:
            cmd += ['-i', ov.image.path]
        cmd += ['-filter_complex', filter_complex, '-map', '[%s]' % last]

        if audio_present:
            achain = []
            if speed != 1.0:
                achain.append('atempo=%.4f' % speed)
            if volume != 1.0:
                achain.append('volume=%.3f' % volume)
            if achain:
                cmd[cmd.index('-filter_complex') + 1] = (
                    filter_complex + ';[0:a]%s[aout]' % ','.join(achain)
                )
                cmd += ['-map', '[aout]']
            else:
                cmd += ['-map', '0:a?']
            cmd += ['-c:a', 'aac', '-b:a', '128k', '-ac', '2']
        else:
            cmd += ['-an']

        cmd += [
            '-c:v', 'libx264',
            '-preset', 'veryfast',
            '-crf', _crf(),
            '-profile:v', 'main',
            '-movflags', '+faststart',
            out_path,
        ]

        result = subprocess.run(cmd, capture_output=True, text=True, timeout=1800)
        if result.returncode != 0 or not os.path.exists(out_path):
            raise RuntimeError(
                'ffmpeg завершился с ошибкой: %s' % (result.stderr or '')[-800:]
            )

        out_info = probe_video(out_path) or {}
        out_duration = out_info.get('duration') or (trim_len / speed)

        # --- Обложка из выбранного кадра ---------------------------------
        cover_time = _to_float(options.get('cover_time'), trim_start)
        # cover_time приходит в координатах исходника — переводим в
        # координаты уже обрезанного и ускоренного файла.
        cover_offset = min(
            max((cover_time - trim_start) / speed, 0.0),
            max(out_duration - 0.1, 0.0),
        )
        thumb_cmd = [
            _ffmpeg_bin(), '-y',
            '-ss', '%.3f' % cover_offset,
            '-i', out_path,
            '-frames:v', '1',
            '-q:v', '3',
            thumb_path,
        ]
        subprocess.run(thumb_cmd, capture_output=True, timeout=120)

        # --- Сохраняем результаты через storage ---------------------------
        with open(out_path, 'rb') as f:
            reel.video_compressed.save(
                '%s.mp4' % reel.id, ContentFile(f.read()), save=False
            )

        if os.path.exists(thumb_path):
            with open(thumb_path, 'rb') as f:
                reel.thumbnail.save(
                    '%s.jpg' % reel.id, ContentFile(f.read()), save=False
                )

        reel.duration = round(out_duration, 2)
        reel.width = out_info.get('width') or info.get('width') or 0
        reel.height = out_info.get('height') or info.get('height') or 0

        data = reel.overlay_data if isinstance(reel.overlay_data, dict) else {}
        data.pop('processing_failed', None)
        data.pop('processing_error', None)
        reel.overlay_data = data
        reel.is_processed = True

        # --- Удаляем тяжёлый исходник (экономия диска на VPS) -------------
        if not _keep_original():
            original_name = reel.video.name
            compressed_name = reel.video_compressed.name
            if original_name and original_name != compressed_name:
                storage = reel.video.storage
                # FileField обязан указывать на существующий файл,
                # поэтому переключаем его на сжатую версию.
                reel.video.name = compressed_name
                reel.save()
                try:
                    if storage.exists(original_name):
                        storage.delete(original_name)
                except Exception:
                    logger.exception(
                        'Не удалось удалить исходник %s рилса %s',
                        original_name, reel.id,
                    )
                return

        reel.save()
    finally:
        shutil.rmtree(tmp_dir, ignore_errors=True)


def _to_float(value, default=0.0):
    try:
        if value is None or value == '':
            return default
        return float(value)
    except (TypeError, ValueError):
        return default


# ---------------------------------------------------------------------------
# Запуск в фоне
# ---------------------------------------------------------------------------
def schedule_processing(reel_id):
    """
    Запустить обработку рилса в фоновом потоке.
    Вызывается после успешного сохранения записи в БД.
    """
    thread = threading.Thread(
        target=process_reel,
        args=(str(reel_id),),
        name='reel-processing-%s' % reel_id,
        daemon=True,
    )
    thread.start()
    return thread
