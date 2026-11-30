"""boards/realtime.py — отправка событий из HTTP-view подключённым клиентам доски."""

from asgiref.sync import async_to_sync
from channels.layers import get_channel_layer


def broadcast(board, payload):
    """Разослать payload всем WebSocket-клиентам доски (см. BoardConsumer.board_event)."""
    layer = get_channel_layer()
    if layer is None:
        return
    async_to_sync(layer.group_send)(board.group_name, {
        'type': 'board.event',
        'payload': payload,
    })
