"""
Бесплатная генерация субтитров с таймкодами на уровне слов.

Использует faster-whisper (открытая реализация OpenAI Whisper),
работает локально на сервере, без внешних платных API.

Установка на сервере:
    pip install faster-whisper

Модель скачивается автоматически при первом запуске (~500 МБ для "small").
Размер модели можно поменять в settings.py:
    WHISPER_MODEL_SIZE = "small"   # tiny / base / small / medium
    - tiny/base  — быстрее, менее точно (подходит для слабых серверов)
    - small      — хороший баланс (рекомендуется, работает на CPU)
    - medium     — точнее, но заметно медленнее на CPU
"""

import os
import subprocess
import tempfile
import threading

from django.conf import settings

_model = None
_model_lock = threading.Lock()

# Whisper на CPU занимает все ядра: транскрибируем строго по одному видео
# за раз в рамках процесса, остальные потоки ждут своей очереди.
_transcribe_lock = threading.Lock()


def _get_model():
    """Ленивая загрузка модели Whisper (один раз на процесс)."""
    global _model
    if _model is None:
        with _model_lock:
            if _model is None:
                from faster_whisper import WhisperModel
                model_size = getattr(settings, 'WHISPER_MODEL_SIZE', 'small')
                # int8 на CPU: минимум памяти, приемлемая скорость
                _model = WhisperModel(model_size, device='cpu', compute_type='int8')
    return _model


def _extract_audio(video_path):
    """Извлекает аудиодорожку в WAV 16 кГц моно (формат, который ждёт Whisper)."""
    fd, audio_path = tempfile.mkstemp(suffix='.wav')
    os.close(fd)
    cmd = [
        'ffmpeg', '-i', video_path,
        '-vn',
        '-ac', '1',
        '-ar', '16000',
        '-c:a', 'pcm_s16le',
        '-y', audio_path,
    ]
    result = subprocess.run(cmd, capture_output=True, text=True, timeout=600)
    if result.returncode != 0 or not os.path.exists(audio_path):
        raise RuntimeError(f"Не удалось извлечь аудио: {result.stderr[:300]}")
    return audio_path


def transcribe_video(video_instance):
    """
    Генерирует пословный транскрипт для видео и сохраняет его в video.transcript.

    Формат transcript (JSON):
    [
        {
            "start": 1.24,
            "end": 4.8,
            "text": "Hello and welcome to the lesson",
            "words": [
                {"w": "Hello", "s": 1.24, "e": 1.6},
                {"w": "and",   "s": 1.62, "e": 1.8},
                ...
            ]
        },
        ...
    ]
    """
    video_instance.subtitle_status = 'processing'
    video_instance.subtitle_error = ''
    video_instance.save(update_fields=['subtitle_status', 'subtitle_error'])

    audio_path = None
    try:
        # Берём сжатое видео, если готово, иначе оригинал
        source = None
        if video_instance.compressed_video:
            try:
                if os.path.exists(video_instance.compressed_video.path):
                    source = video_instance.compressed_video.path
            except Exception:
                pass
        if not source and video_instance.video_file:
            source = video_instance.video_file.path
        if not source or not os.path.exists(source):
            raise RuntimeError("Видеофайл не найден")

        audio_path = _extract_audio(source)

        model = _get_model()
        lang = video_instance.audio_language
        language = None if lang in ('', 'auto') else lang

        with _transcribe_lock:
            segments, info = model.transcribe(
                audio_path,
                language=language,
                word_timestamps=True,
                vad_filter=True,
                beam_size=5,
            )

            transcript = []
            # segments — ленивый генератор: итерация и есть транскрибация,
            # поэтому она должна оставаться внутри блокировки
            for seg in segments:
                words = []
                for word in (seg.words or []):
                    text = (word.word or '').strip()
                    if not text:
                        continue
                    words.append({
                        'w': text,
                        's': round(float(word.start), 2),
                        'e': round(float(word.end), 2),
                    })
                if not words:
                    continue
                transcript.append({
                    'start': round(float(seg.start), 2),
                    'end': round(float(seg.end), 2),
                    'text': (seg.text or '').strip(),
                    'words': words,
                })

        if not transcript:
            raise RuntimeError("Речь в видео не распознана. Проверьте, что в видео есть звук.")

        video_instance.transcript = transcript
        video_instance.detected_language = getattr(info, 'language', '') or ''
        video_instance.subtitle_status = 'ready'
        video_instance.subtitle_error = ''
        video_instance.save(update_fields=[
            'transcript', 'detected_language', 'subtitle_status', 'subtitle_error'
        ])
        return True

    except ImportError:
        video_instance.subtitle_status = 'error'
        video_instance.subtitle_error = (
            "Библиотека faster-whisper не установлена. "
            "Выполните на сервере: pip install faster-whisper"
        )
        video_instance.save(update_fields=['subtitle_status', 'subtitle_error'])
        return False
    except Exception as e:
        video_instance.subtitle_status = 'error'
        video_instance.subtitle_error = str(e)[:500]
        video_instance.save(update_fields=['subtitle_status', 'subtitle_error'])
        return False
    finally:
        if audio_path and os.path.exists(audio_path):
            try:
                os.remove(audio_path)
            except OSError:
                pass
