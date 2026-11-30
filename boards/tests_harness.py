"""Временный интеграционный прогон (запускался в песочнице v0 на stub-моделях
teachers/students). Не является частью приложения — можно удалить."""
import asyncio
import io
import os

import django

os.environ.setdefault('DJANGO_SETTINGS_MODULE', 'proj.settings')
django.setup()

from asgiref.sync import sync_to_async
from channels.testing import WebsocketCommunicator
from django.contrib.auth import get_user_model
from django.test import Client
from django.test.utils import setup_test_environment
from PIL import Image

from boards.models import Board, BoardElement, BoardImage
from boards.consumers import BoardConsumer
from students.models import CourseEnrollment
from teachers.models import Course

setup_test_environment()
User = get_user_model()

for m in (BoardElement, BoardImage, Board, CourseEnrollment, Course, User):
    m.objects.all().delete()
teacher = User.objects.create_user('teacher', password='pw', first_name='Анна', last_name='Петрова')
student = User.objects.create_user('student', password='pw', first_name='Иван')
stranger = User.objects.create_user('stranger', password='pw')
course = Course.objects.create(title='English B1', teacher=teacher)
CourseEnrollment.objects.create(student=student, course=course)

tc, sc, xc = Client(), Client(), Client()
assert tc.login(username='teacher', password='pw')
assert sc.login(username='student', password='pw')
assert xc.login(username='stranger', password='pw')

r = tc.get('/boards/teacher/'); assert r.status_code == 200, r.status_code
r = tc.post('/boards/teacher/create/', {'course': course.pk, 'title': 'Past Simple', 'students_can_edit': 'on', 'require_key': 'on'})
assert r.status_code == 302, r.status_code
board = Board.objects.get()
assert board.requires_key and len(board.access_key) == 6 and board.key_version == 1
print('board created, key =', board.access_key)

r = tc.get(f'/boards/{board.pk}/'); assert r.status_code == 200
assert 'boardConfig' in r.content.decode() and board.access_key in r.content.decode()

r = sc.get(f'/boards/course/{course.pk}/active/'); d = r.json()
assert d['boards'][0]['requires_key'] and not d['boards'][0]['admitted'], d
r = sc.get(f'/boards/{board.pk}/'); assert r.status_code == 302 and 'learn' in r['Location']
r = sc.post(f'/boards/{board.pk}/join/', {'key': 'WRONG1'}); assert r.status_code == 403, r.status_code
r = sc.post(f'/boards/{board.pk}/join/', {'key': board.access_key.lower()}); assert r.status_code == 200 and r.json()['ok']
r = sc.get(f'/boards/{board.pk}/'); assert r.status_code == 200
assert board.access_key not in r.content.decode(), 'key leaked to student page'
assert xc.get(f'/boards/{board.pk}/').status_code == 404
assert xc.post(f'/boards/{board.pk}/join/', {'key': board.access_key}).status_code == 404
assert xc.get('/boards/teacher/').status_code == 200 and b'Past Simple' not in xc.get('/boards/teacher/').content
assert sc.post(f'/boards/{board.pk}/clear/').status_code == 404
assert sc.post(f'/boards/{board.pk}/key/set/').status_code == 404
print('http access rules ok')

buf = io.BytesIO(); Image.new('RGB', (3000, 2000), 'red').save(buf, 'PNG'); buf.seek(0); buf.name = 'x.png'
r = sc.post(f'/boards/{board.pk}/images/upload/', {'file': buf}); d = r.json()
assert r.status_code == 200 and d['ok'] and d['width'] == 1600, d
img_id = d['id']
r = sc.get(d['url']); assert r.status_code == 200 and r['Content-Type'] == 'image/webp'
assert xc.get(d['url']).status_code == 404
fake = io.BytesIO(b'<svg onload=alert(1)></svg>'); fake.name = 'x.png'
r = sc.post(f'/boards/{board.pk}/images/upload/', {'file': fake}); assert r.status_code == 400, r.status_code
print('image pipeline ok')


async def ws(user):
    comm = WebsocketCommunicator(BoardConsumer.as_asgi(), f'/ws/boards/{board.pk}/')
    comm.scope['user'] = user
    comm.scope['url_route'] = {'kwargs': {'board_id': str(board.pk)}}
    return comm


async def recv_until(comm, t, limit=10):
    for _ in range(limit):
        msg = await comm.receive_json_from(timeout=2)
        if msg.get('t') == t:
            return msg
    raise AssertionError(f'no {t}')


async def main():
    t = await ws(teacher); ok, _ = await t.connect(); assert ok
    init = await t.receive_json_from(); assert init['t'] == 'init' and init['me']['role'] == 'teacher'
    await t.receive_json_from()

    s = await ws(student); ok, _ = await s.connect(); assert ok
    init_s = await s.receive_json_from(); assert init_s['me']['can_edit'] is True
    await recv_until(t, 'presence')
    await recv_until(s, 'presence')

    x = await ws(stranger); ok, _ = await x.connect(); assert not ok, 'stranger connected!'

    el = {'id': '11111111-1111-4111-8111-111111111111', 'kind': 'path', 'points': [[0, 0], [10, 10.123456]], 'color': '#FF0000', 'stroke': 999, 'evil': 'x'}
    await s.send_json_to({'t': 'add', 'el': el})
    assert (await recv_until(s, 'error'))['code'] == 'invalid'  # stroke вне диапазона -> отклонено
    el['stroke'] = 6
    await s.send_json_to({'t': 'add', 'el': el})
    msg = await recv_until(s, 'add')
    assert msg['el']['color'] == '#ff0000' and msg['el']['stroke'] == 6 and 'evil' not in msg['el'] and msg['el']['points'][1] == [10, 10.12]
    await recv_until(t, 'add')

    tel = {'id': '22222222-2222-4222-8222-222222222222', 'kind': 'text', 'x': 5, 'y': 5, 'text': 'Hello', 'size': 24, 'color': '#000000'}
    await t.send_json_to({'t': 'add', 'el': tel}); await recv_until(t, 'add'); await recv_until(s, 'add')
    await s.send_json_to({'t': 'delete', 'ids': [tel['id']]})
    err = await recv_until(s, 'error'); assert err['code'] == 'forbidden', err
    assert await sync_to_async(BoardElement.objects.filter(element_id=tel['id']).exists)()

    await s.send_json_to({'t': 'update', 'el': dict(tel, text='hacked')})
    err = await recv_until(s, 'error'); assert err['code'] == 'forbidden'

    await s.send_json_to({'t': 'add', 'el': {'id': '33333333-3333-4333-8333-333333333333', 'kind': 'image', 'image': '99999999-9999-4999-8999-999999999999', 'x': 0, 'y': 0, 'w': 10, 'h': 10}})
    err = await recv_until(s, 'error'); assert err['code'] == 'invalid'
    await s.send_json_to({'t': 'add', 'el': {'id': '33333333-3333-4333-8333-333333333333', 'kind': 'image', 'image': img_id, 'x': 0, 'y': 0, 'w': 10, 'h': 10}})
    assert (await recv_until(s, 'add'))['el']['image'] == img_id
    await recv_until(t, 'add')

    await s.send_to(text_data='not json'); assert (await recv_until(s, 'error'))['code'] == 'bad_json'
    await s.send_json_to({'t': 'add', 'el': {'id': 'nope', 'kind': 'rect'}}); assert (await recv_until(s, 'error'))['code'] == 'invalid'

    r = await sync_to_async(tc.post)(f'/boards/{board.pk}/toggle-edit/'); assert r.json()['students_can_edit'] is False
    st = await recv_until(s, 'settings'); assert st['can_edit'] is False
    await recv_until(t, 'settings')
    await s.send_json_to({'t': 'add', 'el': el}); assert (await recv_until(s, 'error'))['code'] == 'forbidden'
    await sync_to_async(tc.post)(f'/boards/{board.pk}/toggle-edit/'); await recv_until(s, 'settings'); await recv_until(t, 'settings')

    r = await sync_to_async(tc.post)(f'/boards/{board.pk}/key/set/'); new_key = r.json()['access_key']
    kicked = await recv_until(s, 'kicked'); assert kicked['t'] == 'kicked'
    assert (await sync_to_async(sc.get)(f'/boards/{board.pk}/')).status_code == 302
    r = await sync_to_async(sc.post)(f'/boards/{board.pk}/join/', {'key': new_key}); assert r.json()['ok']
    assert (await sync_to_async(sc.get)(f'/boards/{board.pk}/')).status_code == 200

    s2 = await ws(student); ok, _ = await s2.connect(); assert ok
    await s2.receive_json_from()
    await sync_to_async(tc.post)(f'/boards/{board.pk}/clear/'); await recv_until(t, 'clear'); await recv_until(s2, 'clear')
    assert await sync_to_async(BoardElement.objects.count)() == 0
    await sync_to_async(tc.post)(f'/boards/{board.pk}/close/'); await recv_until(s2, 'closed')
    out = await s2.receive_output(timeout=2); assert out['type'] == 'websocket.close', out
    assert (await sync_to_async(sc.get)(f'/boards/{board.pk}/')).status_code == 404
    assert (await sync_to_async(tc.get)(f'/boards/{board.pk}/')).status_code == 200

    await t.disconnect(); await s.disconnect()
    print('websocket rules ok')


asyncio.run(main())
print('ALL TESTS PASSED')
