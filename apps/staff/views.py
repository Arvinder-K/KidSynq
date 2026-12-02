from datetime import datetime, timedelta
import uuid
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views import View

from core.decorators import StaffRequiredMixin
from core.utils.photo_helper import save_profile_photo
from core.models import (
    AuditLog, Daycare, Employee, EmployeeType, ECECredential,
    StaffSchedule, StaffAttendance, LeaveRequest, Classroom,
    ClassroomStudent, CredentialType, User, ClassroomTeacherAssignment
)


def get_user_daycare(user):
    if user.daycare:
        return user.daycare
    return Daycare.objects.first()


class EmployeeListView(StaffRequiredMixin, View):
    template_name = 'staff/list.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        query = request.GET.get('q', '').strip()
        staff = Employee.objects.filter(daycare=daycare).select_related(
            'user').order_by('last_name', 'first_name')

        if query:
            staff = staff.filter(
                Q(first_name__icontains=query) | Q(last_name__icontains=query) |
                Q(email__icontains=query) | Q(phone__icontains=query)
            )

        paginator = Paginator(staff, 20)
        page_obj = paginator.get_page(request.GET.get('page'))
        return render(request, self.template_name, {'page_obj': page_obj, 'q': query})


class EmployeeCreateView(StaffRequiredMixin, View):
    template_name = 'staff/create.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        emp_types = EmployeeType.objects.all()
        return render(request, self.template_name, {'emp_types': emp_types})

    def post(self, request):
        daycare = get_user_daycare(request.user)
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        email = request.POST.get('email', '').strip() or None
        phone = (
            request.POST.get('phone', '').strip()
            or request.POST.get('phone_number', '').strip()
            or request.POST.get('home_phone', '').strip()
        )
        dob_raw = request.POST.get('date_of_birth', '').strip() or None
        emp_type = request.POST.get(
            'employee_type', 'Full-Time').strip() or 'Full-Time'
        role = request.POST.get('role', '').strip()
        next_url = request.POST.get('next', '').strip()
        if not role:
            emp_type_id = request.POST.get('employee_type_id')
            if emp_type_id:
                et = EmployeeType.objects.filter(pk=emp_type_id).first()
                if et:
                    role = et.name
        if not role:
            role = 'RECE Educator'

        hire_date = request.POST.get(
            'hire_date', '').strip() or timezone.now().date()

        if not first_name or not last_name:
            messages.error(request, "First name and last name are required.")
            if next_url and next_url.startswith('/'):
                return redirect(f"{next_url}?panel=new_staff")
            return redirect('daycare_employee_new')

        emp = Employee.objects.create(
            daycare=daycare,
            first_name=first_name,
            last_name=last_name,
            email=email,
            phone=phone,
            date_of_birth=dob_raw,
            employment_type=emp_type,
            role=role,
            job_title=role,
            start_date=hire_date,
        )

        messages.success(
            request, f"Staff member '{first_name} {last_name}' created.")
        if next_url and next_url.startswith('/'):
            return redirect(next_url)
        return redirect('daycare_employee_detail', pk=emp.id)


class EmployeeDetailView(StaffRequiredMixin, View):
    template_name = 'staff/detail.html'

    def get(self, request, pk):
        if request.user.is_superuser:
            emp = get_object_or_404(Employee, pk=pk)
            daycare = emp.daycare
        else:
            daycare = get_user_daycare(request.user)
            emp = get_object_or_404(Employee, pk=pk, daycare=daycare)
        credentials = ECECredential.objects.filter(employee=emp).select_related(
            'credential_type', 'province').order_by('-issue_date')
        credential_types = CredentialType.objects.all().order_by('category', 'name')
        classrooms = Classroom.objects.filter(
            daycare=daycare, deleted_at__isnull=True).order_by('room_name')
        assignments = ClassroomTeacherAssignment.objects.filter(
            employee=emp, status='Active').select_related('classroom')
        primary_assignment = assignments.first()
        schedules = StaffSchedule.objects.filter(
            employee=emp).select_related('classroom').order_by('-date')[:10]
        attendance = StaffAttendance.objects.filter(
            employee=emp).select_related('classroom').order_by('-date')[:10]

        # Login status check
        has_login = emp.user is not None
        linked_user = emp.user
        if not has_login and emp.email:
            linked_user = User.objects.filter(email=emp.email).first()

        # Compliance checks
        today = timezone.now().date()
        valid_creds = []
        for c in credentials:
            is_expired = c.expiry_date and c.expiry_date < today
            expiring_soon = c.expiry_date and not is_expired and (
                c.expiry_date - today).days <= 60
            valid_creds.append({
                'obj': c,
                'is_expired': is_expired,
                'expiring_soon': expiring_soon,
            })

        all_employees = Employee.objects.filter(
            daycare=daycare).order_by('first_name', 'last_name')
        active_tab = request.GET.get('tab', 'profile').strip().lower()
        if active_tab not in ('profile', 'time', 'workload', 'notes', 'reports'):
            active_tab = 'profile'
        active_subtab = request.GET.get('subtab', 'personal').strip().lower()
        valid_subtabs = (
            'personal', 'employment', 'education', 'admin_records',
            'contacts', 'payroll_deposit', 'checklist'
        )
        if active_subtab not in valid_subtabs:
            active_subtab = 'personal'

        active_timesubtab = request.GET.get(
            'timesubtab', 'timesheet').strip().lower()
        valid_timesubtabs = (
            'timesheet', 'timeoff_requests', 'timeoff_options',
            'time_bank', 'schedule', 'overtime'
        )
        if active_timesubtab not in valid_timesubtabs:
            active_timesubtab = 'timesheet'

        date_str = request.GET.get('date', '').strip()
        try:
            selected_date = datetime.strptime(
                date_str, '%Y-%m-%d').date() if date_str else today
        except ValueError:
            selected_date = today

        timesheet_rows = list(
            StaffAttendance.objects.filter(employee=emp, date=selected_date)
            .select_related('classroom')
            .order_by('check_in_time', 'created_at')
        )
        timesheet_entries = []
        total_hours_day = 0.0
        active_activity_label = ''
        for row in timesheet_rows:
            activity_label, activity_val, notes_text = self._extract_row_activity(row)
            is_open = (
                row.check_out_time is None and row.check_in_time is not None and row.status != 'CLOCKED_OUT')
            if is_open:
                active_activity_label = activity_label
            dur = float(row.total_duration_hours or 0.0)
            total_hours_day += dur
            timesheet_entries.append({
                'obj': row,
                'activity_label': activity_label or 'General Shift',
                'activity_val': activity_val,
                'notes_text': notes_text,
                'in_str': row.check_in_time.strftime('%I:%M %p').lstrip('0') if row.check_in_time else '',
                'out_str': row.check_out_time.strftime('%I:%M %p').lstrip('0') if row.check_out_time else '',
                'hours': f"{dur:.2f}",
                'is_open': is_open,
            })

        has_typical_day = AuditLog.objects.filter(
            module='STAFF_TIMESHEET',
            action='TYPICAL_DAY',
            entity_type='Employee',
            entity_id=str(emp.id),
        ).exists()

        leave_requests = list(
            LeaveRequest.objects.filter(employee=emp).select_related(
                'leave_type').order_by('-start_date')[:10]
        )
        workload_rooms = []
        for a in assignments:
            if a.classroom:
                cnt = ClassroomStudent.objects.filter(
                    classroom=a.classroom, status='Active', student__deleted_at__isnull=True
                ).count()
                workload_rooms.append(
                    {'assignment': a, 'classroom': a.classroom, 'enrolled': cnt})

        return render(request, self.template_name, {
            'employee': emp,
            'all_employees': all_employees,
            'credentials': credentials,
            'credential_items': valid_creds,
            'credential_types': credential_types,
            'classrooms': classrooms,
            'assignments': assignments,
            'primary_assignment': primary_assignment,
            'schedules': schedules,
            'attendance': attendance,
            'has_login': has_login,
            'linked_user': linked_user,
            'today': today,
            'active_tab': active_tab,
            'active_subtab': active_subtab,
            'active_timesubtab': active_timesubtab,
            'selected_date': selected_date,
            'timesheet_entries': timesheet_entries,
            'total_hours_day': f"{total_hours_day:.2f}",
            'active_activity_label': active_activity_label,
            'is_tracking_active': any(e['is_open'] for e in timesheet_entries),
            'has_typical_day': has_typical_day,
            'leave_requests': leave_requests,
            'workload_rooms': workload_rooms,
        })

    @staticmethod
    def _parse_time_val(val):
        """Parse 24-hour or 12-hour AM/PM time strings cleanly."""
        cleaned = (val or '').strip().upper()
        if not cleaned or cleaned == ':':
            return None
        for fmt in ('%H:%M', '%I:%M %p', '%I:%M%p'):
            try:
                return datetime.strptime(cleaned, fmt).time()
            except ValueError:
                continue
        return None

    @classmethod
    def _current_client_time(cls, request):
        """Return client browser local time when provided, else server local time."""
        parsed = cls._parse_time_val(request.POST.get('client_time', ''))
        if parsed is not None:
            return parsed.replace(second=0, microsecond=0)
        return timezone.localtime().time().replace(second=0, microsecond=0)

    @staticmethod
    def _parse_ts_date(date_val):
        try:
            return datetime.strptime(date_val, '%Y-%m-%d').date() if date_val else timezone.now().date()
        except ValueError:
            return timezone.now().date()

    @staticmethod
    def _resolve_timesheet_activity(daycare, val, extra_note=''):
        c_obj = None
        parts = []
        if val.startswith('classroom:'):
            cid = val.split(':', 1)[1].strip()
            c_obj = Classroom.objects.filter(pk=cid, daycare=daycare).first()
        elif val.startswith('admin:'):
            parts.append(f"Activity: {val.split(':', 1)[1].strip()}")
        elif val:
            parts.append(f"Activity: {val}")
        if extra_note:
            parts.append(extra_note)
        return c_obj, ' | '.join(parts)

    @staticmethod
    def _extract_row_activity(row):
        """Return (activity_label, activity_val, notes_text) for a StaffAttendance row."""
        activity_label = row.classroom.room_name if row.classroom else ''
        activity_val = f"classroom:{row.classroom_id}" if row.classroom_id else ''
        notes_text = (row.notes or '').strip()
        if not activity_label and notes_text.startswith('Activity:'):
            parts = notes_text.split('|', 1)
            act_name = parts[0].split(':', 1)[1].strip()
            activity_label = act_name
            activity_val = f"admin:{act_name}"
            notes_text = parts[1].strip() if len(parts) > 1 else ''
        return activity_label, activity_val, notes_text

    def _sync_timesheet_form_entries(self, request, emp, daycare, ts_date):
        """Persist existing inline edits and optional new entry row on ts_date."""
        updated_count = 0
        for eid in request.POST.getlist('existing_entry_ids'):
            eid = eid.strip()
            if not eid:
                continue
            att = StaffAttendance.objects.filter(pk=eid, employee=emp).first()
            if not att:
                continue
            r_act = request.POST.get(f'entry_activity_{eid}', '').strip()
            r_in = self._parse_time_val(request.POST.get(f'entry_check_in_{eid}', ''))
            r_out = self._parse_time_val(request.POST.get(f'entry_check_out_{eid}', ''))
            r_note = request.POST.get(f'entry_notes_{eid}', '').strip()
            r_classroom, r_notes = self._resolve_timesheet_activity(daycare, r_act, r_note)
            att.classroom = r_classroom
            att.check_in_time = r_in
            att.check_out_time = r_out
            att.status = 'CLOCKED_IN' if (r_in and not r_out) else 'CLOCKED_OUT'
            att.notes = r_notes
            att.save(update_fields=['classroom', 'check_in_time', 'check_out_time', 'status', 'notes', 'updated_at'])
            updated_count += 1

        activity_val = request.POST.get('activity', '').strip()
        in_time = self._parse_time_val(request.POST.get('check_in', ''))
        out_time = self._parse_time_val(request.POST.get('check_out', ''))
        entry_notes = request.POST.get('entry_notes', '').strip()
        classroom_obj, new_notes = self._resolve_timesheet_activity(daycare, activity_val, entry_notes)

        created_new = False
        if in_time or out_time:
            att_status = 'CLOCKED_IN' if (in_time and not out_time) else 'CLOCKED_OUT'
            StaffAttendance.objects.create(
                daycare=daycare,
                employee=emp,
                classroom=classroom_obj,
                date=ts_date,
                check_in_time=in_time,
                check_out_time=out_time,
                status=att_status,
                notes=new_notes,
                logged_by=request.user,
            )
            created_new = True
        return updated_count, created_new

    def post(self, request, pk):
        if request.user.is_superuser:
            emp = get_object_or_404(Employee, pk=pk)
            daycare = emp.daycare
        else:
            daycare = get_user_daycare(request.user)
            emp = get_object_or_404(Employee, pk=pk, daycare=daycare)
        action = request.POST.get('action')

        if action == 'add_credential':
            credential_type_id = request.POST.get('credential_type_id')
            certificate_number = request.POST.get(
                'certificate_number', '').strip()
            issuing_org = request.POST.get('issuing_organization', '').strip()
            issue_date_str = request.POST.get('issue_date', '').strip()
            expiry_date_str = request.POST.get('expiry_date', '').strip()
            doc_status = request.POST.get(
                'document_status', 'verified').strip()

            if not credential_type_id or not issue_date_str:
                messages.error(
                    request, "Credential type and issue date are required.")
            else:
                cred_type = get_object_or_404(
                    CredentialType, pk=credential_type_id)
                try:
                    issue_date = datetime.strptime(
                        issue_date_str, '%Y-%m-%d').date()
                except ValueError:
                    issue_date = timezone.now().date()

                expiry_date = None
                if expiry_date_str:
                    try:
                        expiry_date = datetime.strptime(
                            expiry_date_str, '%Y-%m-%d').date()
                    except ValueError:
                        pass

                ECECredential.objects.create(
                    daycare=daycare,
                    employee=emp,
                    credential_type=cred_type,
                    certificate_number=certificate_number or None,
                    issuing_organization=issuing_org or None,
                    issue_date=issue_date,
                    expiry_date=expiry_date,
                    document_status=doc_status
                )
                messages.success(
                    request, f"Certificate '{cred_type.name}' recorded successfully.")

        elif action == 'delete_credential':
            cred_id = request.POST.get('credential_id')
            ECECredential.objects.filter(pk=cred_id, employee=emp).delete()
            messages.success(request, "Certificate record removed.")

        elif action == 'toggle_status':
            emp.status = 'inactive' if (
                emp.status or 'active').lower() == 'active' else 'active'
            emp.save(update_fields=['status', 'updated_at'])
            messages.success(
                request, f"{emp.first_name} {emp.last_name} marked as {emp.status.upper()}.")

        elif action == 'update_photo':
            ok, msg = save_profile_photo(request, emp)
            if ok:
                messages.success(request, msg)
            else:
                messages.error(request, msg)

        elif action == 'update_info':
            first_name = request.POST.get('first_name', '').strip()
            last_name = request.POST.get('last_name', '').strip()
            email = request.POST.get('email', '').strip()
            phone = (
                request.POST.get('phone', '').strip()
                or request.POST.get('home_phone', '').strip()
            )
            hire_date_str = request.POST.get('hire_date', '').strip()
            dob_str = request.POST.get('date_of_birth', '').strip()
            classroom_id = request.POST.get('classroom_id')

            if first_name:
                emp.first_name = first_name
            if last_name:
                emp.last_name = last_name
            if 'preferred_name' in request.POST:
                emp.preferred_name = request.POST.get(
                    'preferred_name', '').strip() or None
            if 'email' in request.POST:
                emp.email = email or None
            if 'phone' in request.POST or 'home_phone' in request.POST:
                emp.phone = phone or None
            if 'role' in request.POST and request.POST.get('role', '').strip():
                emp.role = request.POST.get('role', '').strip()
                emp.job_title = request.POST.get(
                    'job_title', '').strip() or emp.role
            if 'employment_type' in request.POST:
                emp.employment_type = request.POST.get(
                    'employment_type', 'Full-Time').strip() or 'Full-Time'

            if hire_date_str:
                try:
                    emp.start_date = datetime.strptime(
                        hire_date_str, '%Y-%m-%d').date()
                except ValueError:
                    pass
            if dob_str:
                try:
                    emp.date_of_birth = datetime.strptime(
                        dob_str, '%Y-%m-%d').date()
                except ValueError:
                    pass
            emp.save()

            if classroom_id:
                classroom = Classroom.objects.filter(
                    pk=classroom_id, daycare=daycare).first()
                if classroom:
                    ClassroomTeacherAssignment.objects.update_or_create(
                        daycare=daycare,
                        employee=emp,
                        defaults={'classroom': classroom,
                                  'status': 'Active', 'assignment_type': 'Primary'}
                    )

            if emp.user:
                if first_name:
                    emp.user.first_name = first_name
                if last_name:
                    emp.user.last_name = last_name
                if email:
                    emp.user.email = email
                emp.user.save()

            messages.success(
                request, f"Staff details for {emp.first_name} {emp.last_name} updated successfully.")

        elif action == 'activate_login':
            password = request.POST.get('password', '').strip() or 'Staff2026!'

            if emp.user:
                emp.user.set_password(password)
                emp.user.is_active = True
                emp.user.save()
            else:
                linked_user = User.objects.filter(
                    email=emp.email).first() if emp.email else None
                if linked_user:
                    linked_user.set_password(password)
                    linked_user.is_active = True
                    linked_user.save()
                    emp.user = linked_user
                    emp.save()
                else:
                    base_username = (emp.email.split(
                        '@')[0] if emp.email else f"{emp.first_name.lower()}.{emp.last_name.lower()}").strip()
                    username = base_username
                    counter = 1
                    while User.objects.filter(username=username).exists():
                        username = f"{base_username}_{counter}"
                        counter += 1

                    user = User.objects.create(
                        username=username,
                        email=emp.email or f"{username}@sunnydays.example.com",
                        first_name=emp.first_name,
                        last_name=emp.last_name,
                        daycare=daycare,
                        is_active=True,
                        is_staff=False
                    )
                    user.set_password(password)
                    user.save()
                    emp.user = user
                    emp.save()

            messages.success(
                request, f"Staff login activated for {emp.first_name}! Email: {emp.user.email} | Temporary Password: {password}")

        elif action == 'reset_password':
            new_password = request.POST.get(
                'new_password', '').strip() or 'Staff2026!'

            if not emp.user:
                linked_user = User.objects.filter(
                    email=emp.email).first() if emp.email else None
                if linked_user:
                    emp.user = linked_user
                    emp.save()
                else:
                    base_username = (emp.email.split(
                        '@')[0] if emp.email else f"{emp.first_name.lower()}.{emp.last_name.lower()}").strip()
                    username = base_username
                    counter = 1
                    while User.objects.filter(username=username).exists():
                        username = f"{base_username}_{counter}"
                        counter += 1
                    user = User.objects.create(
                        username=username,
                        email=emp.email or f"{username}@sunnydays.example.com",
                        first_name=emp.first_name,
                        last_name=emp.last_name,
                        daycare=daycare,
                        is_active=True,
                        is_staff=False
                    )
                    emp.user = user
                    emp.save()

            emp.user.set_password(new_password)
            emp.user.is_active = True
            emp.user.save()
            messages.success(
                request, f"Password for {emp.first_name} {emp.last_name} reset to '{new_password}'.")

        elif action == 'save_timesheet_entry':
            ts_date = self._parse_ts_date(
                request.POST.get('timesheet_date', '').strip())
            updated_count, created_new = self._sync_timesheet_form_entries(request, emp, daycare, ts_date)

            if created_new or updated_count:
                messages.success(
                    request, f"Time sheet saved for {emp.first_name} on {ts_date.strftime('%b %d, %Y')}.")
            else:
                messages.error(
                    request, "Select an Activity or enter a Check-In time.")
            return redirect(
                f"{reverse('daycare_employee_detail', kwargs={'pk': pk})}?tab=time&timesubtab=timesheet&date={ts_date.isoformat()}"
            )

        elif action == 'save_typical_day':
            ts_date = self._parse_ts_date(request.POST.get('timesheet_date', '').strip())
            self._sync_timesheet_form_entries(request, emp, daycare, ts_date)
            rows = list(
                StaffAttendance.objects.filter(employee=emp, date=ts_date)
                .select_related('classroom')
                .order_by('check_in_time', 'created_at')
            )
            payload = []
            for row in rows:
                _, act_val, notes_text = self._extract_row_activity(row)
                payload.append({
                    'activity': act_val,
                    'check_in': row.check_in_time.strftime('%H:%M') if row.check_in_time else '',
                    'check_out': row.check_out_time.strftime('%H:%M') if row.check_out_time else '',
                    'notes': notes_text,
                })
            if not payload:
                messages.error(request, f"Add at least one entry before saving a typical day for {emp.first_name}.")
            else:
                existing_log = AuditLog.objects.filter(
                    module='STAFF_TIMESHEET',
                    action='TYPICAL_DAY',
                    entity_type='Employee',
                    entity_id=str(emp.id),
                ).order_by('-created_at').first()
                if existing_log:
                    existing_log.new_values = {'entries': payload}
                    existing_log.user = request.user
                    existing_log.save(update_fields=['new_values', 'user'])
                else:
                    AuditLog.objects.create(
                        action='TYPICAL_DAY',
                        module='STAFF_TIMESHEET',
                        entity_type='Employee',
                        entity_id=str(emp.id),
                        new_values={'entries': payload},
                        user=request.user,
                    )
                messages.success(request, f"Saved typical day ({len(payload)} entries) for {emp.first_name}.")
            return redirect(
                f"{reverse('daycare_employee_detail', kwargs={'pk': pk})}?tab=time&timesubtab=timesheet&date={ts_date.isoformat()}"
            )

        elif action == 'load_typical_day':
            ts_date = self._parse_ts_date(request.POST.get('timesheet_date', '').strip())
            log = AuditLog.objects.filter(
                module='STAFF_TIMESHEET',
                action='TYPICAL_DAY',
                entity_type='Employee',
                entity_id=str(emp.id),
            ).order_by('-created_at').first()
            entries = (log.new_values or {}).get('entries', []) if log else []
            if not entries:
                messages.error(request, f"No typical day saved yet for {emp.first_name}.")
            else:
                StaffAttendance.objects.filter(employee=emp, date=ts_date).delete()
                for item in entries:
                    c_obj, n_str = self._resolve_timesheet_activity(
                        daycare, item.get('activity', ''), item.get('notes', '')
                    )
                    in_t = self._parse_time_val(item.get('check_in', ''))
                    out_t = self._parse_time_val(item.get('check_out', ''))
                    StaffAttendance.objects.create(
                        daycare=daycare,
                        employee=emp,
                        classroom=c_obj,
                        date=ts_date,
                        check_in_time=in_t,
                        check_out_time=out_t,
                        status='CLOCKED_IN' if (in_t and not out_t) else 'CLOCKED_OUT',
                        notes=n_str,
                        logged_by=request.user,
                    )
                messages.success(request, f"Loaded typical day for {emp.first_name} on {ts_date.strftime('%b %d, %Y')}.")
            return redirect(
                f"{reverse('daycare_employee_detail', kwargs={'pk': pk})}?tab=time&timesubtab=timesheet&date={ts_date.isoformat()}"
            )

        elif action == 'delete_timesheet_entry':
            att_id = request.POST.get('attendance_id', '').strip()
            date_val = request.POST.get('timesheet_date', '').strip()
            StaffAttendance.objects.filter(pk=att_id, employee=emp).delete()
            messages.success(request, "Time sheet entry removed.")
            suffix = f"&date={date_val}" if date_val else ""
            return redirect(
                f"{reverse('daycare_employee_detail', kwargs={'pk': pk})}?tab=time&timesubtab=timesheet{suffix}"
            )

        elif action == 'stop_timesheet_entry':
            att_id = request.POST.get('attendance_id', '').strip()
            date_val = request.POST.get('timesheet_date', '').strip()
            now_local = self._current_client_time(request)
            att = StaffAttendance.objects.filter(
                pk=att_id, employee=emp).first()
            if att:
                att.check_out_time = now_local
                att.status = 'CLOCKED_OUT'
                att.save(update_fields=[
                         'check_out_time', 'status', 'updated_at'])
                messages.success(
                    request, f"Stopped time tracking for {emp.first_name}.")
            suffix = f"&date={date_val}" if date_val else ""
            return redirect(
                f"{reverse('daycare_employee_detail', kwargs={'pk': pk})}?tab=time&timesubtab=timesheet{suffix}"
            )

        elif action in ('start_timesheet_entry', 'switch_timesheet_activity'):
            ts_date = self._parse_ts_date(
                request.POST.get('timesheet_date', '').strip())
            now_local = self._current_client_time(request)
            activity_val = request.POST.get('activity', '').strip()

            # Close any currently open activity row on ts_date before starting the next
            StaffAttendance.objects.filter(
                employee=emp, date=ts_date, check_out_time__isnull=True
            ).update(check_out_time=now_local, status='CLOCKED_OUT')

            classroom_obj, notes_str = self._resolve_timesheet_activity(
                daycare, activity_val)
            if not classroom_obj and not notes_str and action == 'start_timesheet_entry':
                primary = ClassroomTeacherAssignment.objects.filter(
                    employee=emp, status='Active'
                ).select_related('classroom').first()
                if primary and primary.classroom:
                    classroom_obj = primary.classroom

            StaffAttendance.objects.create(
                daycare=daycare,
                employee=emp,
                classroom=classroom_obj,
                date=ts_date,
                check_in_time=now_local,
                check_out_time=None,
                status='CLOCKED_IN',
                notes=notes_str,
                logged_by=request.user,
            )
            label = classroom_obj.room_name if classroom_obj else (
                notes_str.replace('Activity: ', '') or 'Shift')
            messages.success(
                request, f"Now tracking '{label}' for {emp.first_name}.")
            return redirect(
                f"{reverse('daycare_employee_detail', kwargs={'pk': pk})}?tab=time&timesubtab=timesheet&date={ts_date.isoformat()}"
            )

        tab_redirect = request.POST.get('tab', 'profile').strip().lower()
        subtab_redirect = request.POST.get(
            'subtab', 'personal').strip().lower()
        if action in ('add_credential', 'delete_credential'):
            tab_redirect = 'profile'
            subtab_redirect = 'education'
        return redirect(
            f"{reverse('daycare_employee_detail', kwargs={'pk': pk})}?tab={tab_redirect}&subtab={subtab_redirect}"
        )


class StaffDashboardView(StaffRequiredMixin, View):
    template_name = 'staff/dashboard.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        total_staff = Employee.objects.filter(
            daycare=daycare, status='active').count()
        credentials_expiring = ECECredential.objects.filter(
            employee__daycare=daycare, expiry_date__lte=timezone.now().date() +
            timedelta(days=60)
        ).count()
        pending_leave = LeaveRequest.objects.filter(
            employee__daycare=daycare, status='pending').count()

        return render(request, self.template_name, {
            'total_staff': total_staff,
            'credentials_expiring': credentials_expiring,
            'pending_leave': pending_leave,
        })


class CredentialDashboardView(StaffRequiredMixin, View):
    template_name = 'staff/credentials.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        today = timezone.now().date()
        credentials = ECECredential.objects.filter(
            employee__daycare=daycare).select_related('employee').order_by('expiry_date')

        return render(request, self.template_name, {
            'credentials': credentials,
            'today': today
        })


class StaffSchedulingView(StaffRequiredMixin, View):
    template_name = 'staff/scheduling.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)

        # Parse anchor date or week parameter
        date_param = request.GET.get('date') or request.GET.get('week')
        if date_param:
            try:
                anchor_date = datetime.strptime(date_param, '%Y-%m-%d').date()
            except ValueError:
                anchor_date = timezone.now().date()
        else:
            anchor_date = timezone.now().date()

        start_week = anchor_date - timedelta(days=anchor_date.weekday())
        end_week = start_week + timedelta(days=6)
        prev_week = start_week - timedelta(days=7)
        next_week = start_week + timedelta(days=7)
        today = timezone.now().date()

        # Filtering parameters
        emp_filter = request.GET.get('employee_id', '').strip()
        room_filter = request.GET.get('classroom_id', '').strip()
        type_filter = request.GET.get('shift_type', '').strip()

        schedules_qs = StaffSchedule.objects.filter(
            daycare=daycare, date__range=[start_week, end_week]
        ).select_related('employee', 'classroom').order_by('date', 'shift_start')

        if emp_filter:
            schedules_qs = schedules_qs.filter(employee_id=emp_filter)
        if room_filter:
            schedules_qs = schedules_qs.filter(classroom_id=room_filter)
        if type_filter:
            schedules_qs = schedules_qs.filter(shift_type=type_filter)

        schedules = list(schedules_qs)

        # Build 7-day calendar data structure (Monday to Sunday)
        days_of_week = ['Monday', 'Tuesday', 'Wednesday',
                        'Thursday', 'Friday', 'Saturday', 'Sunday']
        week_days = []
        for i in range(7):
            current_date = start_week + timedelta(days=i)
            day_schedules = [s for s in schedules if s.date == current_date]
            week_days.append({
                'name': days_of_week[i],
                'date': current_date,
                'date_str': current_date.strftime('%Y-%m-%d'),
                'is_today': current_date == today,
                'schedules': day_schedules,
                'count': len(day_schedules),
            })

        employees = Employee.objects.filter(
            daycare=daycare, status__iexact='active').order_by('first_name', 'last_name')
        classrooms = Classroom.objects.filter(
            daycare=daycare, deleted_at__isnull=True).order_by('room_name')

        # Calculate total scheduled hours for the week
        total_scheduled_hours = round(
            sum(getattr(s, 'total_shift_hours', 0.0) for s in schedules), 1)

        # Build staff timeline matrix for modern roster view
        staff_timeline = []
        for emp in employees:
            emp_days = []
            for i in range(7):
                c_date = start_week + timedelta(days=i)
                day_emp_shifts = [
                    s for s in schedules if s.employee_id == emp.id and s.date == c_date]
                emp_days.append({
                    'date': c_date,
                    'is_today': c_date == today,
                    'shifts': day_emp_shifts,
                })
            emp_total_hrs = round(sum(getattr(s, 'total_shift_hours', 0.0)
                                  for s in schedules if s.employee_id == emp.id), 1)
            staff_timeline.append({
                'employee': emp,
                'days': emp_days,
                'total_hours': emp_total_hrs,
                'shifts_count': sum(len(d['shifts']) for d in emp_days),
            })

        return render(request, self.template_name, {
            'schedules': schedules,
            'week_days': week_days,
            'employees': employees,
            'classrooms': classrooms,
            'start_week': start_week,
            'end_week': end_week,
            'prev_week': prev_week,
            'next_week': next_week,
            'today': today,
            'current_date_str': anchor_date.strftime('%Y-%m-%d'),
            'selected_emp': emp_filter,
            'selected_room': room_filter,
            'selected_type': type_filter,
            'total_shifts_count': len(schedules),
            'total_scheduled_hours': total_scheduled_hours,
            'staff_timeline': staff_timeline,
        })

    def post(self, request):
        daycare = get_user_daycare(request.user)
        action = request.POST.get('action')
        week_anchor = request.POST.get('week_anchor', '').strip()

        if action == 'create_shift':
            employee_id = request.POST.get('employee_id')
            shift_date = request.POST.get('shift_date')
            shift_start = request.POST.get('shift_start', '08:30').strip()
            shift_end = request.POST.get('shift_end', '17:00').strip()
            shift_type = request.POST.get('shift_type', 'regular').strip()
            classroom_id = request.POST.get('classroom_id')
            status = request.POST.get('status', 'scheduled').strip()
            notes = request.POST.get('notes', '').strip()

            if not employee_id or not shift_date or not shift_start or not shift_end:
                messages.error(
                    request, "Staff member, date, start time, and end time are required.")
            else:
                emp = get_object_or_404(
                    Employee, pk=employee_id, daycare=daycare)
                classroom = Classroom.objects.filter(
                    pk=classroom_id, daycare=daycare).first() if classroom_id else None

                # Check duplicate shift for same employee and date/start
                existing = StaffSchedule.objects.filter(
                    employee=emp, date=shift_date, shift_start=shift_start
                ).first()
                if existing:
                    messages.warning(
                        request, f"A shift starting at {shift_start} on {shift_date} already exists for {emp.first_name} {emp.last_name}.")
                else:
                    StaffSchedule.objects.create(
                        daycare=daycare,
                        employee=emp,
                        date=shift_date,
                        shift_start=shift_start,
                        shift_end=shift_end,
                        shift_type=shift_type,
                        classroom=classroom,
                        status=status,
                        notes=notes,
                        created_by=request.user
                    )
                    messages.success(
                        request, f"Shift scheduled for {emp.first_name} {emp.last_name} on {shift_date} ({shift_start} - {shift_end}).")
                    week_anchor = shift_date

        elif action == 'delete_shift':
            schedule_id = request.POST.get('schedule_id')
            sched = get_object_or_404(
                StaffSchedule, pk=schedule_id, daycare=daycare)
            emp_name = f"{sched.employee.first_name} {sched.employee.last_name}"
            sched_date = sched.date
            sched.delete()
            messages.success(
                request, f"Shift on {sched_date} for {emp_name} was removed.")
            week_anchor = sched_date.strftime('%Y-%m-%d')

        elif action == 'copy_week':
            target_date_str = request.POST.get('target_week_start')
            source_start_str = request.POST.get('source_week_start')
            try:
                source_start = datetime.strptime(
                    source_start_str, '%Y-%m-%d').date()
                target_start = datetime.strptime(
                    target_date_str, '%Y-%m-%d').date()
                source_end = source_start + timedelta(days=6)
                offset_days = (target_start - source_start).days

                source_shifts = StaffSchedule.objects.filter(
                    daycare=daycare, date__range=[source_start, source_end])
                copied_count = 0
                for s in source_shifts:
                    new_date = s.date + timedelta(days=offset_days)
                    if not StaffSchedule.objects.filter(employee=s.employee, date=new_date, shift_start=s.shift_start).exists():
                        StaffSchedule.objects.create(
                            daycare=daycare,
                            employee=s.employee,
                            date=new_date,
                            shift_start=s.shift_start,
                            shift_end=s.shift_end,
                            shift_type=s.shift_type,
                            classroom=s.classroom,
                            status='scheduled',
                            notes=s.notes,
                            created_by=request.user
                        )
                        copied_count += 1
                messages.success(
                    request, f"Copied {copied_count} shift(s) to week starting {target_start.strftime('%b %d, %Y')}.")
                week_anchor = target_date_str
            except Exception as e:
                messages.error(request, f"Failed to copy shifts: {str(e)}")

        redirect_url = f"{request.path}?date={week_anchor}" if week_anchor else request.path
        return redirect(redirect_url)


class StaffAttendanceView(StaffRequiredMixin, View):
    template_name = 'staff/attendance.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        today = timezone.now().date()
        date_query = request.GET.get(
            'date', today.strftime('%Y-%m-%d')).strip()

        try:
            target_date = datetime.strptime(date_query, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            target_date = today
            date_query = today.strftime('%Y-%m-%d')

        staff_attendance = StaffAttendance.objects.filter(
            daycare=daycare, date=target_date
        ).select_related('employee', 'classroom', 'logged_by').order_by('-clock_in', '-check_in_time')

        employees = Employee.objects.filter(
            daycare=daycare, status='active').order_by('first_name', 'last_name')
        classrooms = Classroom.objects.filter(
            daycare=daycare, deleted_at__isnull=True).order_by('room_name')

        # Schedules for this target date
        schedules = StaffSchedule.objects.filter(
            daycare=daycare, date=target_date).select_related('employee', 'classroom')
        scheduled_emp_map = {s.employee_id: s for s in schedules}

        # Attendance counts and stats
        on_duty_count = staff_attendance.filter(
            status__in=['CLOCKED_IN', 'checked_in', 'present']).count()
        on_break_count = staff_attendance.filter(status='ON_BREAK').count()
        clocked_out_count = staff_attendance.filter(
            status__in=['CLOCKED_OUT', 'checked_out']).count()

        total_hours = sum(
            record.total_duration_hours or 0.0 for record in staff_attendance)

        # Unclocked active employees available for quick punch
        clocked_emp_ids = set(
            staff_attendance.values_list('employee_id', flat=True))
        unclocked_employees = [
            e for e in employees if e.id not in clocked_emp_ids]

        return render(request, self.template_name, {
            'staff_attendance': staff_attendance,
            'employees': employees,
            'unclocked_employees': unclocked_employees,
            'classrooms': classrooms,
            'selected_date': date_query,
            'target_date': target_date,
            'today': today,
            'on_duty_count': on_duty_count,
            'on_break_count': on_break_count,
            'clocked_out_count': clocked_out_count,
            'total_hours': round(total_hours, 2),
            'scheduled_emp_map': scheduled_emp_map,
        })

    def post(self, request):
        daycare = get_user_daycare(request.user)
        action = request.POST.get('action')
        date_str = request.POST.get(
            'date', timezone.now().strftime('%Y-%m-%d')).strip()

        try:
            target_date = datetime.strptime(date_str, '%Y-%m-%d').date()
        except (ValueError, TypeError):
            target_date = timezone.now().date()
            date_str = target_date.strftime('%Y-%m-%d')

        redirect_url = f"/daycare/staff/attendance/?date={date_str}"

        if action == 'clock_in':
            employee_id = request.POST.get('employee_id')
            classroom_id = request.POST.get('classroom_id')
            notes = request.POST.get('notes', '').strip()

            if not employee_id:
                messages.error(
                    request, "Please select an educator to clock in.")
            else:
                emp = get_object_or_404(
                    Employee, pk=employee_id, daycare=daycare)
                classroom = Classroom.objects.filter(
                    pk=classroom_id, daycare=daycare).first() if classroom_id else None

                existing = StaffAttendance.objects.filter(
                    daycare=daycare, employee=emp, date=target_date, status__in=[
                        'CLOCKED_IN', 'ON_BREAK']
                ).first()
                if existing:
                    messages.warning(
                        request, f"{emp.first_name} {emp.last_name} is already clocked in today.")
                else:
                    now = timezone.now()
                    StaffAttendance.objects.create(
                        daycare=daycare,
                        employee=emp,
                        classroom=classroom,
                        date=target_date,
                        clock_in=now,
                        check_in_time=now.time(),
                        status='CLOCKED_IN',
                        approval_status='APPROVED',
                        logged_by=request.user,
                        created_by=request.user,
                        notes=notes or None
                    )
                    messages.success(
                        request, f"{emp.first_name} {emp.last_name} clocked in successfully at {now.strftime('%I:%M %p')}.")

        elif action == 'clock_out':
            record_id = request.POST.get('record_id')
            record = get_object_or_404(
                StaffAttendance, pk=record_id, daycare=daycare)
            now = timezone.now()
            record.clock_out = now
            record.check_out_time = now.time()
            record.status = 'CLOCKED_OUT'
            record.updated_by = request.user
            record.save()
            messages.success(
                request, f"{record.employee.first_name} {record.employee.last_name} clocked out successfully at {now.strftime('%I:%M %p')}. Total: {record.total_duration_hours} hrs.")

        elif action == 'toggle_break':
            record_id = request.POST.get('record_id')
            record = get_object_or_404(
                StaffAttendance, pk=record_id, daycare=daycare)
            if record.status == 'ON_BREAK':
                record.status = 'CLOCKED_IN'
                messages.success(
                    request, f"{record.employee.first_name} {record.employee.last_name} resumed duty from break.")
            else:
                record.status = 'ON_BREAK'
                messages.info(
                    request, f"{record.employee.first_name} {record.employee.last_name} is now on break.")
            record.updated_by = request.user
            record.save()

        elif action == 'manual_entry':
            employee_id = request.POST.get('employee_id')
            classroom_id = request.POST.get('classroom_id')
            in_time_str = request.POST.get('clock_in_time', '').strip()
            out_time_str = request.POST.get('clock_out_time', '').strip()
            status_val = request.POST.get('status', 'CLOCKED_IN').strip()
            notes = request.POST.get('notes', '').strip()

            if not employee_id or not in_time_str:
                messages.error(
                    request, "Educator and clock-in time are required.")
            else:
                emp = get_object_or_404(
                    Employee, pk=employee_id, daycare=daycare)
                classroom = Classroom.objects.filter(
                    pk=classroom_id, daycare=daycare).first() if classroom_id else None

                t_in = datetime.strptime(in_time_str, '%H:%M').time()
                dt_in = timezone.make_aware(datetime.combine(target_date, t_in)) if timezone.is_naive(
                    datetime.combine(target_date, t_in)) else datetime.combine(target_date, t_in)

                dt_out = None
                t_out = None
                if out_time_str:
                    t_out = datetime.strptime(out_time_str, '%H:%M').time()
                    dt_out = timezone.make_aware(datetime.combine(target_date, t_out)) if timezone.is_naive(
                        datetime.combine(target_date, t_out)) else datetime.combine(target_date, t_out)
                    if status_val == 'CLOCKED_IN':
                        status_val = 'CLOCKED_OUT'

                StaffAttendance.objects.create(
                    daycare=daycare,
                    employee=emp,
                    classroom=classroom,
                    date=target_date,
                    clock_in=dt_in,
                    check_in_time=t_in,
                    clock_out=dt_out,
                    check_out_time=t_out,
                    status=status_val,
                    approval_status='APPROVED',
                    logged_by=request.user,
                    created_by=request.user,
                    notes=notes or None
                )
                messages.success(
                    request, f"Attendance record saved for {emp.first_name} {emp.last_name}.")

        return redirect(redirect_url)


class StaffTimesheetsView(StaffRequiredMixin, View):
    template_name = 'staff/timesheets.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        records = StaffAttendance.objects.filter(
            daycare=daycare).select_related('employee').order_by('-date')[:30]
        return render(request, self.template_name, {'records': records})


class LeaveManagementView(StaffRequiredMixin, View):
    template_name = 'staff/leave.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        from apps.daycare.services.scheduling import LeaveService
        from core.models import LeaveType

        leave_types = LeaveService.get_or_create_default_leave_types(daycare)
        employees = Employee.objects.filter(
            daycare=daycare, status='Active').order_by('first_name', 'last_name')

        status_filter = request.GET.get('status', 'all')
        requests_qs = LeaveRequest.objects.filter(daycare=daycare).select_related(
            'employee', 'leave_type', 'approved_by').order_by('-created_at')

        today = timezone.now().date()
        total_count = requests_qs.count()
        pending_count = requests_qs.filter(status='pending').count()
        approved_count = requests_qs.filter(status='approved').count()
        active_today_count = requests_qs.filter(
            status='approved', start_date__lte=today, end_date__gte=today).count()

        if status_filter == 'pending':
            requests = requests_qs.filter(status='pending')
        elif status_filter == 'approved':
            requests = requests_qs.filter(status='approved')
        elif status_filter == 'rejected':
            requests = requests_qs.filter(status='rejected')
        else:
            requests = requests_qs

        return render(request, self.template_name, {
            'requests': requests,
            'employees': employees,
            'leave_types': leave_types,
            'status_filter': status_filter,
            'total_count': total_count,
            'pending_count': pending_count,
            'approved_count': approved_count,
            'active_today_count': active_today_count,
            'today': today,
        })

    def post(self, request):
        daycare = get_user_daycare(request.user)
        action = request.POST.get('action')

        if action == 'create_leave':
            employee_id = request.POST.get('employee_id')
            leave_type_id = request.POST.get('leave_type_id')
            start_date_str = request.POST.get('start_date')
            end_date_str = request.POST.get('end_date')
            reason = request.POST.get('reason', '').strip()
            notes = request.POST.get('notes', '').strip()
            direct_approve = request.POST.get('direct_approve') == 'true'

            if not employee_id or not leave_type_id or not start_date_str or not end_date_str:
                messages.error(
                    request, "Please fill in all required fields (Employee, Leave Type, Start Date, End Date).")
                return redirect('daycare_leave')

            try:
                start_date = datetime.strptime(
                    start_date_str, '%Y-%m-%d').date()
                end_date = datetime.strptime(end_date_str, '%Y-%m-%d').date()
            except ValueError:
                messages.error(request, "Invalid date format.")
                return redirect('daycare_leave')

            if start_date > end_date:
                messages.error(
                    request, "End date cannot be earlier than start date.")
                return redirect('daycare_leave')

            employee = get_object_or_404(
                Employee, pk=employee_id, daycare=daycare)
            from core.models import LeaveType
            leave_type = get_object_or_404(
                LeaveType, pk=leave_type_id, daycare=daycare)

            initial_status = 'approved' if direct_approve else (
                'approved' if not leave_type.requires_approval else 'pending')
            approved_by = request.user if initial_status == 'approved' else None
            reviewed_at = timezone.now() if initial_status == 'approved' else None

            LeaveRequest.objects.create(
                daycare=daycare,
                employee=employee,
                leave_type=leave_type,
                start_date=start_date,
                end_date=end_date,
                reason=reason,
                notes=notes,
                status=initial_status,
                approved_by=approved_by,
                reviewed_at=reviewed_at
            )
            messages.success(
                request, f"Leave recorded successfully for {employee.first_name} {employee.last_name}.")
            return redirect('daycare_leave')

        elif action == 'approve':
            request_id = request.POST.get('request_id')
            leave_req = get_object_or_404(
                LeaveRequest, pk=request_id, daycare=daycare)
            leave_req.status = 'approved'
            leave_req.approved_by = request.user
            leave_req.reviewed_at = timezone.now()
            leave_req.save()
            messages.success(
                request, f"Leave request for {leave_req.employee.first_name} {leave_req.employee.last_name} has been approved.")
            return redirect('daycare_leave')

        elif action == 'reject':
            request_id = request.POST.get('request_id')
            rejection_reason = request.POST.get('rejection_reason', '').strip()
            leave_req = get_object_or_404(
                LeaveRequest, pk=request_id, daycare=daycare)
            leave_req.status = 'rejected'
            leave_req.rejection_reason = rejection_reason
            leave_req.reviewed_at = timezone.now()
            leave_req.save()
            messages.info(
                request, f"Leave request for {leave_req.employee.first_name} {leave_req.employee.last_name} has been declined.")
            return redirect('daycare_leave')

        return redirect('daycare_leave')


class OvertimeManagementView(StaffRequiredMixin, View):
    template_name = 'staff/overtime.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        return render(request, self.template_name, {'daycare': daycare})


class ShiftSwapCenterView(StaffRequiredMixin, View):
    template_name = 'staff/shift_swaps.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        return render(request, self.template_name, {'daycare': daycare})


class StaffShortageView(StaffRequiredMixin, View):
    template_name = 'staff/shortages.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        return render(request, self.template_name, {'daycare': daycare})
