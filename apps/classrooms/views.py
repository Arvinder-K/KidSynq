import json
from datetime import datetime
from django.contrib import messages
from django.shortcuts import render, redirect, get_object_or_404
from django.utils import timezone
from django.views import View

from core.decorators import StaffRequiredMixin
from core.models import (
    Daycare, Classroom, ClassroomTeacherAssignment, ClassroomStudent, Student,
    StudentAttendance, StaffAttendance, Program, RatioRule
)

def get_user_daycare(user):
    if hasattr(user, 'daycare') and user.daycare:
        return user.daycare
    if hasattr(user, 'employee_profile') and user.employee_profile.daycare:
        return user.employee_profile.daycare
    return Daycare.objects.first()

class ClassroomListView(StaffRequiredMixin, View):
    template_name = 'classrooms/list.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        room_type = request.GET.get('type', '').strip().lower()
        today = timezone.now().date()

        qs = Classroom.objects.filter(
            daycare=daycare, deleted_at__isnull=True
        ).select_related('program').order_by('room_name')

        list_title = 'Daycare Room List'
        card_heading = 'Daycare Rooms'
        if room_type == 'dayhome':
            qs = qs.filter(program__name__icontains='dayhome')
            list_title = 'Dayhome Room List'
            card_heading = 'Dayhome Rooms'
        elif room_type in ('out_of_school', 'osc'):
            qs = qs.filter(program__name__icontains='out of school')
            list_title = 'Out of School Room List'
            card_heading = 'Out of School Rooms'
        elif room_type == 'all':
            list_title = 'All Rooms List'
            card_heading = 'All Rooms'

        classrooms = list(qs)
        room_ids = [r.id for r in classrooms]

        enrolment_map = {}
        for ce in ClassroomStudent.objects.filter(
            classroom_id__in=room_ids, status='Active', student__deleted_at__isnull=True
        ):
            enrolment_map[ce.classroom_id] = enrolment_map.get(ce.classroom_id, 0) + 1

        signed_in_map = {}
        for att in StudentAttendance.objects.filter(
            daycare=daycare, attendance_date=today, classroom_id__in=room_ids,
            attendance_status__in=['present', 'checked_in', 'PRESENT', 'CHECKED_IN', 'IN']
        ):
            signed_in_map[att.classroom_id] = signed_in_map.get(att.classroom_id, 0) + 1

        room_rows = []
        for idx, room in enumerate(classrooms, start=1):
            room_rows.append({
                'index': idx,
                'room': room,
                'is_active': (room.status or 'Active').lower() == 'active',
                'enrolment_count': enrolment_map.get(room.id, 0),
                'signed_in_count': signed_in_map.get(room.id, 0),
            })

        programs = Program.objects.filter(daycare=daycare, deleted_at__isnull=True).order_by('sort_order', 'name')
        return render(request, self.template_name, {
            'classrooms': classrooms,
            'room_rows': room_rows,
            'programs': programs,
            'room_type': room_type or 'daycare',
            'list_title': list_title,
            'card_heading': card_heading,
        })

    def post(self, request):
        daycare = get_user_daycare(request.user)
        action = request.POST.get('action', '').strip()
        room_id = request.POST.get('room_id', '').strip()
        room = get_object_or_404(Classroom, pk=room_id, daycare=daycare, deleted_at__isnull=True)

        if action == 'toggle_active':
            is_active = (room.status or 'Active').lower() == 'active'
            room.status = 'Inactive' if is_active else 'Active'
            room.save(update_fields=['status', 'updated_at'])
            messages.success(request, f"Room '{room.room_name}' marked {room.status}.")
        elif action == 'delete_room':
            room.deleted_at = timezone.now()
            room.save(update_fields=['deleted_at', 'updated_at'])
            messages.success(request, f"Room '{room.room_name}' removed.")

        room_type = request.GET.get('type', '').strip()
        if room_type:
            return redirect(f"{request.path}?type={room_type}")
        return redirect('daycare_classrooms')

class ClassroomCreateEditView(StaffRequiredMixin, View):
    template_name = 'classrooms/form.html'

    @staticmethod
    def _parse_room_settings(notes_str):
        defaults = {
            'show_sign_in_all': False,
            'show_sign_out_all': False,
            'nap_time_enabled': False,
            'nap_start': '12:00 pm',
            'nap_end': '2:30 pm',
            'restrict_attendance_times': True,
            'attendance_start': '6:45 am',
            'attendance_end': '6:45 pm',
        }
        if not notes_str:
            return defaults
        try:
            data = json.loads(notes_str)
            if isinstance(data, dict):
                defaults.update(data)
        except Exception:
            pass
        return defaults

    def get(self, request, pk=None):
        daycare = get_user_daycare(request.user)
        room = get_object_or_404(Classroom, pk=pk, daycare=daycare) if pk else None
        programs = Program.objects.filter(daycare=daycare, deleted_at__isnull=True).order_by('sort_order', 'name')
        room_settings = self._parse_room_settings(room.notes if room else '')
        return render(request, self.template_name, {
            'classroom': room,
            'programs': programs,
            'room_settings': room_settings,
        })

    def post(self, request, pk=None):
        daycare = get_user_daycare(request.user)
        name = request.POST.get('name', '').strip()
        description = request.POST.get('description', '').strip()
        capacity_raw = request.POST.get('capacity', '10').strip()
        color = request.POST.get('color', '#4FC4DB').strip() or '#4FC4DB'
        status_val = 'Active' if request.POST.get('is_active') in ('on', 'true', '1', 'Active') else 'Inactive'
        program_val = (request.POST.get('program_id') or request.POST.get('program') or '').strip()
        next_url = request.POST.get('next', '').strip()

        if not name:
            messages.error(request, "Room name is required.")
            if next_url and next_url.startswith('/'):
                return redirect(f"{next_url}?panel=new_room")
            return redirect('daycare_classroom_new')

        try:
            capacity = max(1, int(capacity_raw))
        except Exception:
            capacity = 10

        program_obj = None
        if program_val:
            program_obj = Program.objects.filter(daycare=daycare, pk=program_val).first() if len(program_val) >= 32 else None
            if not program_obj:
                program_obj = Program.objects.filter(daycare=daycare, name__iexact=program_val).first()
                if not program_obj:
                    program_obj = Program.objects.create(daycare=daycare, name=program_val)

        settings_payload = json.dumps({
            'show_sign_in_all': request.POST.get('show_sign_in_all') in ('on', 'true', '1'),
            'show_sign_out_all': request.POST.get('show_sign_out_all') in ('on', 'true', '1'),
            'nap_time_enabled': request.POST.get('nap_time_enabled') in ('on', 'true', '1'),
            'nap_start': request.POST.get('nap_start', '12:00 pm').strip(),
            'nap_end': request.POST.get('nap_end', '2:30 pm').strip(),
            'restrict_attendance_times': request.POST.get('restrict_attendance_times') in ('on', 'true', '1'),
            'attendance_start': request.POST.get('attendance_start', '6:45 am').strip(),
            'attendance_end': request.POST.get('attendance_end', '6:45 pm').strip(),
        })

        if pk:
            room = get_object_or_404(Classroom, pk=pk, daycare=daycare)
            room.room_name = name
            room.description = description
            room.capacity = capacity
            room.color = color
            room.status = status_val
            room.program = program_obj
            room.notes = settings_payload
            room.save()
            messages.success(request, f"Room '{name}' updated.")
        else:
            room = Classroom.objects.create(
                daycare=daycare,
                room_name=name,
                description=description,
                capacity=capacity,
                color=color,
                status=status_val,
                program=program_obj,
                notes=settings_payload,
            )
            messages.success(request, f"Room '{name}' created.")

        if next_url and next_url.startswith('/'):
            return redirect(next_url)
        return redirect('daycare_classrooms')

def _format_age(dob, ref_date):
    if not dob:
        return "-"
    years = ref_date.year - dob.year - ((ref_date.month, ref_date.day) < (dob.month, dob.day))
    months = ref_date.month - dob.month - (ref_date.day < dob.day)
    if months < 0:
        months += 12
    y_label = "year" if years == 1 else "years"
    m_label = "month" if months == 1 else "months"
    return f"{max(0, years)} {y_label} {months} {m_label}"


class ClassroomDetailView(StaffRequiredMixin, View):
    template_name = 'classrooms/detail.html'

    def get(self, request, pk):
        daycare = get_user_daycare(request.user)
        room = get_object_or_404(Classroom, pk=pk, daycare=daycare)
        all_classrooms = Classroom.objects.filter(daycare=daycare, deleted_at__isnull=True).order_by('room_name')

        # Assigned students in this room
        assigned_enrollments = ClassroomStudent.objects.filter(
            classroom=room, status='Active', student__deleted_at__isnull=True
        ).select_related('student').order_by('student__last_name', 'student__first_name')

        students = [ce.student for ce in assigned_enrollments]
        assigned_student_ids = [s.id for s in students]

        # Build current primary group map across daycare
        all_active_enrollments = ClassroomStudent.objects.filter(
            classroom__daycare=daycare, status='Active'
        ).select_related('classroom')
        primary_room_map = {}
        for ce in all_active_enrollments:
            if ce.student_id not in primary_room_map:
                primary_room_map[ce.student_id] = ce.classroom.room_name

        # Candidate students for Assign Children table (exclude already assigned to this room)
        today = timezone.now().date()
        unassigned_students = Student.objects.filter(
            daycare=daycare, status__iexact='Active', deleted_at__isnull=True
        ).exclude(id__in=assigned_student_ids).order_by('first_name', 'last_name')

        avatar_colors = ['#0284c7', '#ec4899', '#f59e0b', '#0d9488', '#8b5cf6', '#ef4444']
        assign_candidates = []
        for idx, s in enumerate(unassigned_students):
            assign_candidates.append({
                'student': s,
                'status_label': s.status or 'Active',
                'current_group': primary_room_map.get(s.id, 'Unassigned'),
                'birthdate_str': s.dob.strftime('%Y-%m-%d') if s.dob else '-',
                'age_display': _format_age(s.dob, today),
                'avatar_color': avatar_colors[idx % len(avatar_colors)],
                'initials': f"{(s.first_name or '')[:1]}{(s.last_name or '')[:1]}".upper() or 'C',
            })

        # Candidate students for Remove Children table
        remove_candidates = []
        for idx, s in enumerate(students):
            remove_candidates.append({
                'student': s,
                'status_label': s.status or 'Active',
                'current_group': room.room_name,
                'birthdate_str': s.dob.strftime('%Y-%m-%d') if s.dob else '-',
                'age_display': _format_age(s.dob, today),
                'avatar_color': avatar_colors[idx % len(avatar_colors)],
                'initials': f"{(s.first_name or '')[:1]}{(s.last_name or '')[:1]}".upper() or 'C',
            })

        # Today's attendance
        att_records = StudentAttendance.objects.filter(
            daycare=daycare, attendance_date=today, student_id__in=assigned_student_ids
        )
        attendance_map = {att.student_id: att for att in att_records}

        student_rows = []
        signed_in_count = 0
        for s in students:
            att = attendance_map.get(s.id)
            raw_status = (att.attendance_status or '').upper() if att else ''
            if raw_status in ('IN', 'PRESENT', 'CHECKED_IN'):
                norm_status = 'IN'
                signed_in_count += 1
            elif raw_status in ('ABS', 'ABSENT'):
                norm_status = 'ABS'
            else:
                norm_status = 'OUT'

            student_rows.append({
                'student': s,
                'status': norm_status,
                'check_in': att.check_in_time.strftime('%I:%M %p').lstrip('0') if att and att.check_in_time else '',
                'check_out': att.check_out_time.strftime('%I:%M %p').lstrip('0') if att and att.check_out_time else '',
            })

        signed_out_count = len(students) - signed_in_count
        teachers = ClassroomTeacherAssignment.objects.filter(classroom=room).select_related('employee')

        return render(request, self.template_name, {
            'classroom': room,
            'all_classrooms': all_classrooms,
            'students': students,
            'student_rows': student_rows,
            'assigned_count': len(students),
            'unassigned_students': unassigned_students,
            'assign_candidates': assign_candidates,
            'remove_candidates': remove_candidates,
            'attendance_map': attendance_map,
            'signed_in_count': signed_in_count,
            'signed_out_count': signed_out_count,
            'today': today,
            'teachers': teachers
        })

    def post(self, request, pk):
        daycare = get_user_daycare(request.user)
        room = get_object_or_404(Classroom, pk=pk, daycare=daycare)
        action = request.POST.get('action')

        if action == 'assign':
            student_ids = request.POST.getlist('student_ids')
            assignment_type = request.POST.get('assignment_type', 'primary')
            effective_mode = request.POST.get('effective_mode', 'immediate')
            effective_date_str = request.POST.get('effective_date', '').strip()

            start_date = timezone.now().date()
            if effective_mode == 'scheduled' and effective_date_str:
                try:
                    start_date = datetime.strptime(effective_date_str, '%Y-%m-%d').date()
                except ValueError:
                    pass

            assigned_count = 0
            for sid in student_ids:
                student_obj = Student.objects.filter(id=sid, daycare=daycare).first()
                if student_obj:
                    if assignment_type == 'primary':
                        ClassroomStudent.objects.filter(
                            student=student_obj, status='Active'
                        ).exclude(classroom=room).update(status='Transferred', end_date=start_date)

                    cs, created = ClassroomStudent.objects.get_or_create(
                        classroom=room, student=student_obj,
                        defaults={'status': 'Active', 'start_date': start_date}
                    )
                    if not created:
                        cs.status = 'Active'
                        cs.start_date = start_date
                        cs.end_date = None
                        cs.save()
                    assigned_count += 1
            messages.success(request, f"Successfully assigned {assigned_count} children to {room.room_name}.")

        elif action == 'remove':
            student_ids = request.POST.getlist('student_ids')
            removed_count = ClassroomStudent.objects.filter(
                classroom=room, student_id__in=student_ids
            ).update(status='Inactive')
            messages.success(request, f"Successfully removed {removed_count} children from {room.room_name}.")

        elif action == 'mark_attendance':
            student_id = request.POST.get('student_id')
            status = request.POST.get('status', 'IN').upper()
            today = timezone.now().date()
            time_now = timezone.now().time()
            student_obj = Student.objects.filter(id=student_id, daycare=daycare).first()
            if student_obj:
                att, _ = StudentAttendance.objects.get_or_create(
                    daycare=daycare, student=student_obj, attendance_date=today,
                    defaults={'classroom': room, 'attendance_status': status}
                )
                att.attendance_status = status
                att.classroom = room
                if status == 'IN':
                    if not att.check_in_time:
                        att.check_in_time = time_now
                elif status == 'OUT':
                    att.check_out_time = time_now
                att.save()
            messages.success(request, f"Updated attendance for {student_obj.first_name}.")

        elif action == 'mark_all':
            status = request.POST.get('status', 'IN').upper()
            today = timezone.now().date()
            time_now = timezone.now().time()
            assigned = ClassroomStudent.objects.filter(classroom=room, status='Active')
            for cs in assigned:
                att, _ = StudentAttendance.objects.get_or_create(
                    daycare=daycare, student=cs.student, attendance_date=today,
                    defaults={'classroom': room, 'attendance_status': status}
                )
                att.attendance_status = status
                att.classroom = room
                if status == 'IN':
                    if not att.check_in_time:
                        att.check_in_time = time_now
                elif status == 'OUT':
                    att.check_out_time = time_now
                att.save()
            messages.success(request, f"Marked all children in {room.room_name} as {status}.")

        return redirect('daycare_classroom_detail', pk=pk)

class RatioMonitoringView(StaffRequiredMixin, View):
    template_name = 'daycare/ratio/live_monitor.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        today = timezone.now().date()
        classrooms = Classroom.objects.filter(daycare=daycare, deleted_at__isnull=True)

        room_data = []
        for room in classrooms:
            children_present = StudentAttendance.objects.filter(
                classroom=room, attendance_date=today, attendance_status__in=['present', 'checked_in', 'PRESENT', 'CHECKED_IN']
            ).count()
            educators_present = StaffAttendance.objects.filter(
                date=today, status__in=['CLOCKED_IN', 'present', 'checked_in']
            ).count() or 1
            ratio = round(children_present / educators_present, 1)

            room_data.append({
                'room': room,
                'children': children_present,
                'educators': educators_present,
                'ratio': ratio,
                'compliant': ratio <= 8
            })

        return render(request, self.template_name, {'room_data': room_data, 'today': today})

class DaycareRatioRulesView(StaffRequiredMixin, View):
    template_name = 'daycare/ratio/rules.html'
    def get(self, request):
        daycare = get_user_daycare(request.user)
        rules = RatioRule.objects.filter(daycare=daycare)
        return render(request, self.template_name, {'rules': rules})

class ProgramsDashboardView(StaffRequiredMixin, View):
    template_name = 'daycare/programs/programs.html'
    def get(self, request):
        daycare = get_user_daycare(request.user)
        programs = Program.objects.filter(daycare=daycare)
        return render(request, self.template_name, {'programs': programs})

class AgeGroupManagementView(StaffRequiredMixin, View):
    template_name = 'daycare/programs/age_groups.html'
    def get(self, request):
        daycare = get_user_daycare(request.user)
        rules = RatioRule.objects.filter(daycare=daycare)
        return render(request, self.template_name, {'rules': rules})
