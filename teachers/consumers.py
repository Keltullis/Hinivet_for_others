# teachers/consumers.py
import json
from datetime import timedelta

from channels.generic.websocket import AsyncWebsocketConsumer
from channels.db import database_sync_to_async
from django.utils import timezone
from .models import Course, WeeklyActivity
from students.models import CourseEnrollment, ItemProgress


class CourseProgressConsumer(AsyncWebsocketConsumer):
    async def connect(self):
        self.course_id = self.scope['url_route']['kwargs']['course_id']
        self.room_group_name = f'course_progress_{self.course_id}'
        
        # Join room group
        await self.channel_layer.group_add(
            self.room_group_name,
            self.channel_name
        )
        
        await self.accept()
        
        # Send initial data
        await self.send_initial_data()

    async def disconnect(self, close_code):
        # Leave room group
        await self.channel_layer.group_discard(
            self.room_group_name,
            self.channel_name
        )

    async def receive(self, text_data):
        """Receive message from WebSocket"""
        data = json.loads(text_data)
        action = data.get('action')
        
        if action == 'record_activity':
            student_id = data.get('student_id')
            item_id = data.get('item_id')
            activity_type = data.get('type')
            
            if student_id and item_id:
                await self.record_activity(student_id, item_id, activity_type)
                await self.broadcast_update()

    async def send_initial_data(self):
        """Send initial progress data"""
        data = await self.get_course_data()
        await self.send(text_data=json.dumps({
            'type': 'initial',
            'data': data
        }))

    async def broadcast_update(self):
        """Broadcast update to all connected clients"""
        data = await self.get_course_data()
        await self.channel_layer.group_send(
            self.room_group_name,
            {
                'type': 'progress_update',
                'data': data
            }
        )

    async def progress_update(self, event):
        """Send progress update to WebSocket"""
        await self.send(text_data=json.dumps({
            'type': 'update',
            'data': event['data']
        }))

    @database_sync_to_async
    def get_course_data(self):
        """Get current course progress data"""
        try:
            course = Course.objects.get(pk=self.course_id)
            enrollments = CourseEnrollment.objects.filter(course=course).select_related('student')
            total_items = course.get_total_items_count()
            
            students_data = []
            for enrollment in enrollments:
                completed_items = ItemProgress.objects.filter(
                    enrollment=enrollment,
                    is_completed=True
                ).count()
                
                progress_percentage = (completed_items / total_items * 100) if total_items > 0 else 0
                
                # Determine risk status
                if progress_percentage >= 80:
                    status = {'label': 'Опережает', 'class': 'ahead', 'icon': 'fas fa-rocket'}
                elif progress_percentage >= 50:
                    status = {'label': 'В норме', 'class': 'on_track', 'icon': 'fas fa-check-circle'}
                elif progress_percentage >= 25:
                    status = {'label': 'Под риском', 'class': 'at_risk', 'icon': 'fas fa-exclamation-triangle'}
                else:
                    status = {'label': 'Отстает', 'class': 'behind', 'icon': 'fas fa-hourglass-half'}
                
                students_data.append({
                    'id': enrollment.student.id,
                    'name': f"{enrollment.student.first_name} {enrollment.student.last_name}".strip() or enrollment.student.username,
                    'email': enrollment.student.email,
                    'progress': round(progress_percentage, 1),
                    'completed_items': completed_items,
                    'total_items': total_items,
                    'status': status['label'],
                    'status_class': status['class'],
                    'status_icon': status['icon'],
                    'last_activity': enrollment.last_accessed.isoformat() if enrollment.last_accessed else None,
                })
            
            # Реальная недельная активность из фактических завершений (ItemProgress)
            weekly_activity = []
            for i in range(12):
                week_end = timezone.now().date() - timedelta(days=7 * i)
                week_start = week_end - timedelta(days=6)
                total = ItemProgress.objects.filter(
                    enrollment__course=course,
                    is_completed=True,
                    completed_at__date__gte=week_start,
                    completed_at__date__lte=week_end,
                ).count()
                weekly_activity.insert(0, {
                    'week': f"Нед {12 - i}",
                    'total': total,
                })
            
            return {
                'students': students_data,
                'weekly_activity': weekly_activity,
                'total_students': enrollments.count(),
                'last_updated': timezone.now().isoformat()
            }
        except Exception as e:
            return {'error': str(e)}

    @database_sync_to_async
    def record_activity(self, student_id, item_id, activity_type):
        """Record student activity"""
        try:
            course = Course.objects.get(pk=self.course_id)
            enrollment = CourseEnrollment.objects.get(course=course, student_id=student_id)
            
            # Update last activity
            enrollment.last_accessed = timezone.now()
            enrollment.save(update_fields=['last_accessed'])
            
            # Update weekly activity
            today = timezone.now().date()
            week_start = today - timedelta(days=today.weekday())
            week_activity, created = WeeklyActivity.objects.get_or_create(
                course=course,
                week_start=week_start,
                defaults={
                    'lessons_completed': 0,
                    'exercises_completed': 0,
                    'tests_completed': 0,
                    'active_students_count': 0
                }
            )
            
            if activity_type == 'lesson':
                week_activity.lessons_completed += 1
            elif activity_type == 'exercise':
                week_activity.exercises_completed += 1
            elif activity_type == 'test':
                week_activity.tests_completed += 1
            
            week_activity.save()
            
            return True
        except Exception as e:
            print(f"Error recording activity: {e}")
            return False
