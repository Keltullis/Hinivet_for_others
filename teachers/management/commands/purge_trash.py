"""
Окончательное удаление контента, лежащего в корзине дольше срока хранения.

Запуск вручную:  python manage.py purge_trash
Прод: добавить в cron / systemd timer, раз в сутки:
    0 4 * * * cd /path/to/project && python manage.py purge_trash
"""
from django.core.management.base import BaseCommand

from teachers.services.trash import TRASH_RETENTION_DAYS, purge_expired


class Command(BaseCommand):
    help = f'Удаляет навсегда объекты, находящиеся в корзине дольше {TRASH_RETENTION_DAYS} дней.'

    def handle(self, *args, **options):
        purged = purge_expired()
        self.stdout.write(self.style.SUCCESS(f'Очищено объектов: {purged}'))
