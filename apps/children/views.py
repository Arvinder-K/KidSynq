import uuid
from decimal import Decimal
from django.contrib import messages
from django.core.paginator import Paginator
from django.db.models import Q, Sum
from django.shortcuts import render, redirect, get_object_or_404
from django.urls import reverse
from django.utils import timezone
from django.views import View

from core.decorators import StaffRequiredMixin
from core.utils.photo_helper import save_profile_photo
from core.models import (
    Daycare, Student, StudentEmergencyContact, StudentPickup,
    StudentAttendance, Classroom, ClassroomStudent, Program, DailyReport,
    RegistrationApplication, WaitlistEntry,
    Family, FamilyChild, FamilyGuardian, Guardian,
    Invoice, InvoiceItem, Payment, ChildSubsidyProfile,
    IncidentReport, ConsentFormAssignment, FeeStructure,
    User, GuardianInvitation
)


def get_user_daycare(user):
    if user.daycare:
        return user.daycare
    return Daycare.objects.first()


class ChildListView(StaffRequiredMixin, View):
    template_name = 'children/list.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        query = request.GET.get('q', '').strip()
        room_filter = request.GET.get('room', '').strip()
        status_filter = request.GET.get('status', 'active').strip()

        children = Student.objects.filter(daycare=daycare, deleted_at__isnull=True).prefetch_related(
            'classroom_enrollments__classroom').order_by('last_name', 'first_name')

        if query:
            children = children.filter(
                Q(first_name__icontains=query) | Q(last_name__icontains=query) |
                Q(medical_notes__icontains=query) | Q(
                    allergies__icontains=query)
            )
        if room_filter:
            children = children.filter(
                classroom_enrollments__classroom_id=room_filter, classroom_enrollments__status='Active')
        if status_filter and status_filter != 'all':
            children = children.filter(status__iexact=status_filter)

        classrooms = Classroom.objects.filter(
            daycare=daycare, deleted_at__isnull=True).order_by('room_name')
        paginator = Paginator(children, 20)
        page_obj = paginator.get_page(request.GET.get('page'))

        return render(request, self.template_name, {
            'page_obj': page_obj,
            'classrooms': classrooms,
            'q': query,
            'room': room_filter,
            'status': status_filter
        })


class ChildCreateView(StaffRequiredMixin, View):
    template_name = 'children/form.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        families = Family.objects.filter(daycare=daycare).order_by('family_name')
        selected_family_id = request.GET.get('family_id', '').strip()
        selected_family = None
        if selected_family_id:
            selected_family = families.filter(id=selected_family_id).first()

        classrooms = Classroom.objects.filter(
            daycare=daycare, deleted_at__isnull=True).order_by('room_name')
        programs = Program.objects.filter(daycare=daycare).order_by('name')
        fee_structures = FeeStructure.objects.filter(
            daycare=daycare, is_active=True).order_by('name')
        return render(request, self.template_name, {
            'families': families,
            'selected_family': selected_family,
            'selected_family_id': str(selected_family.id) if selected_family else '',
            'classrooms': classrooms,
            'programs': programs,
            'fee_structures': fee_structures,
        })

    def post(self, request):
        daycare = get_user_daycare(request.user)
        family_id = request.POST.get('family_id', '').strip()
        first_name = request.POST.get('first_name', '').strip()
        last_name = request.POST.get('last_name', '').strip()
        preferred_name = request.POST.get('preferred_name', '').strip()
        dob = request.POST.get('date_of_birth')
        gender = request.POST.get('gender', 'unspecified')
        classroom_id = request.POST.get('classroom_id')
        enrollment_date = request.POST.get(
            'enrollment_date') or timezone.now().date()
        medical_info = request.POST.get('medical_info', '').strip()
        dietary_restrictions = request.POST.get(
            'dietary_restrictions', '').strip()
        doctor_name = request.POST.get('doctor_name', '').strip()
        doctor_phone = request.POST.get('doctor_phone', '').strip()
        hospital_name = request.POST.get('hospital_name', '').strip()

        guardian_first_name = request.POST.get(
            'guardian_first_name', '').strip()
        guardian_last_name = request.POST.get('guardian_last_name', '').strip()
        guardian_relation = request.POST.get(
            'guardian_relationship', 'Parent').strip()
        guardian_phone = request.POST.get('guardian_phone', '').strip()
        guardian_email = request.POST.get('guardian_email', '').strip()
        guardian_address = request.POST.get('guardian_address', '').strip()
        new_family_name = request.POST.get('family_name', '').strip()

        # Resolve or validate Family first (Each child is a member of a family)
        family = None
        if family_id:
            family = Family.objects.filter(id=family_id, daycare=daycare).first()
            if not family:
                messages.error(request, "Selected family was not found. Please create or select a valid family first.")
                return redirect('daycare_family_new')
        elif not (new_family_name or guardian_first_name or guardian_last_name or guardian_email or guardian_phone):
            messages.error(
                request,
                "Each child is a member of a family, so you must first create or select a family, then add a child to that family."
            )
            return redirect('daycare_family_new')

        if not first_name or not last_name:
            messages.error(request, "First name and last name are required.")
            if family:
                return redirect(f"{reverse('daycare_child_new')}?family_id={family.id}")
            return redirect('daycare_child_new')

        # 1. Resolve/Create Family Record First
        if not family:
            computed_family_name = new_family_name or f"{guardian_last_name or last_name} Family"
            primary_contact_name = f"{guardian_first_name} {guardian_last_name}".strip()
            family, _ = Family.objects.get_or_create(
                daycare=daycare,
                family_name=computed_family_name,
                defaults={
                    'primary_contact': primary_contact_name or computed_family_name,
                    'primary_phone': guardian_phone,
                    'primary_email': guardian_email,
                    'address': guardian_address,
                    'status': 'Active'
                }
            )
            if guardian_first_name or guardian_phone or guardian_email:
                g_obj, _ = Guardian.objects.get_or_create(
                    daycare=daycare,
                    first_name=guardian_first_name or first_name,
                    last_name=guardian_last_name or last_name,
                    defaults={
                        'phone': guardian_phone,
                        'email': guardian_email or None,
                        'status': 'Active'
                    }
                )
                FamilyGuardian.objects.get_or_create(
                    family=family,
                    guardian=g_obj,
                    defaults={'relationship': guardian_relation,
                              'is_primary': True, 'status': 'Active'}
                )

        # 2. Create Student & Link to Family
        student = Student.objects.create(
            daycare=daycare,
            first_name=first_name,
            last_name=last_name,
            preferred_name=preferred_name,
            dob=dob if dob else None,
            gender=gender,
            joining_date=enrollment_date,
            admission_date=enrollment_date,
            medical_notes=medical_info,
            dietary_restrictions=dietary_restrictions,
            doctor_name=doctor_name,
            doctor_phone=doctor_phone,
            hospital_name=hospital_name,
            status='Active'
        )
        FamilyChild.objects.get_or_create(family=family, student=student)

        # 3. Classroom Enrollment
        if classroom_id:
            ClassroomStudent.objects.create(
                student=student,
                classroom_id=classroom_id,
                status='Active',
                start_date=enrollment_date
            )

        # 4. Attach Initial Invoice & Payment Option
        attach_invoice = request.POST.get('attach_invoice') in [
            'true', 'on', '1']
        invoice_obj = None
        payment_obj = None

        if attach_invoice:
            invoice_desc = request.POST.get(
                'invoice_description', '').strip() or 'Monthly Childcare Tuition'
            raw_amount = request.POST.get('invoice_amount') or '1150.00'
            try:
                subtotal = Decimal(str(raw_amount))
            except Exception:
                subtotal = Decimal('1150.00')

            apply_cwelcc = request.POST.get('apply_cwelcc') in [
                'true', 'on', '1']
            if apply_cwelcc:
                discount = (subtotal * Decimal('0.5275')
                            ).quantize(Decimal('0.01'))
                total_amount = max(Decimal('0.00'), subtotal - discount)
                ChildSubsidyProfile.objects.create(
                    daycare=daycare,
                    student=student,
                    family=family,
                    program_name='CWELCC (Canada-Wide Early Learning & Child Care)',
                    subsidy_type='Fee Reduction',
                    subsidy_rate=Decimal('52.75'),
                    parent_co_pay_amount=total_amount,
                    is_active=True,
                    effective_from=enrollment_date
                )
            else:
                discount = Decimal('0.00')
                total_amount = subtotal

            payment_action = request.POST.get('payment_action', 'pay_now')
            due_date = request.POST.get('due_date') or (
                timezone.now().date() + timezone.timedelta(days=14))
            pay_method = 'ETRANSFER'
            txn_ref = f"TXN-{uuid.uuid4().hex[:8].upper()}"
            payer_name = (
                f"{guardian_first_name} {guardian_last_name}".strip()
                or (family.primary_contact or family.family_name)
            )
            pay_date = timezone.now().date()

            if payment_action == 'pay_now':
                paid_str = request.POST.get('paid_amount') or str(total_amount)
                try:
                    amount_paid = Decimal(str(paid_str))
                except Exception:
                    amount_paid = total_amount

                balance_due = max(Decimal('0.00'), total_amount - amount_paid)
                inv_status = 'PAID' if balance_due <= Decimal(
                    '0.00') else 'PARTIALLY_PAID'
                pay_method = request.POST.get('payment_method', 'ETRANSFER')
                txn_ref = request.POST.get(
                    'transaction_reference') or txn_ref
                payer_name = request.POST.get(
                    'payer_name') or payer_name
                pay_date = request.POST.get(
                    'payment_date') or pay_date
            else:
                amount_paid = Decimal('0.00')
                balance_due = total_amount
                inv_status = 'ISSUED'

            invoice_num = f"INV-{timezone.now().strftime('%Y%m')}-{uuid.uuid4().hex[:4].upper()}"
            invoice_obj = Invoice.objects.create(
                daycare=daycare,
                family=family,
                student=student,
                invoice_number=invoice_num,
                invoice_type='STANDARD',
                issue_date=timezone.now().date(),
                due_date=due_date,
                subtotal=subtotal,
                discount=discount,
                discount_total=discount,
                total_amount=total_amount,
                amount_paid=amount_paid,
                balance_due=balance_due,
                status=inv_status,
                currency='CAD',
                notes=invoice_desc
            )

            InvoiceItem.objects.create(
                invoice=invoice_obj,
                description=invoice_desc,
                quantity=1,
                unit_price=subtotal,
                subtotal=subtotal,
                total=subtotal
            )
            if apply_cwelcc and discount > 0:
                InvoiceItem.objects.create(
                    invoice=invoice_obj,
                    description='CWELCC 52.75% Provincial Fee Reduction',
                    quantity=1,
                    unit_price=-discount,
                    subtotal=-discount,
                    total=-discount
                )

            if payment_action == 'pay_now' and amount_paid > 0:
                receipt_num = f"REC-{timezone.now().strftime('%Y%m')}-{uuid.uuid4().hex[:4].upper()}"
                payment_obj = Payment.objects.create(
                    daycare=daycare,
                    invoice=invoice_obj,
                    family=family,
                    student=student,
                    receipt_number=receipt_num,
                    amount=amount_paid,
                    currency='CAD',
                    payment_date=pay_date,
                    payment_method=pay_method,
                    status='COMPLETED',
                    transaction_reference=txn_ref,
                    payer_name=payer_name,
                    notes='Initial child enrollment fee receipt'
                )

        if invoice_obj and payment_obj:
            messages.success(
                request, f"Child '{first_name} {last_name}' enrolled successfully! Invoice '{invoice_obj.invoice_number}' created and Payment Receipt '{payment_obj.receipt_number}' generated.")
            return redirect(f"/daycare/children/{student.id}/?tab=billing")
        elif invoice_obj:
            messages.success(
                request, f"Child '{first_name} {last_name}' enrolled successfully with attached statement '{invoice_obj.invoice_number}'.")
            return redirect(f"/daycare/children/{student.id}/?tab=billing")
        else:
            messages.success(
                request, f"Child '{first_name} {last_name}' enrolled successfully.")
            return redirect('daycare_child_detail', pk=student.id)


class ChildDetailView(StaffRequiredMixin, View):
    template_name = 'children/detail.html'

    def get(self, request, pk):
        if request.user.is_superuser:
            child = get_object_or_404(Student, pk=pk)
            daycare = child.daycare
        else:
            daycare = get_user_daycare(request.user)
            child = get_object_or_404(Student, pk=pk, daycare=daycare)
        tab = request.GET.get('tab', 'overview')

        # 1. Classroom Allocation
        current_enrollment = ClassroomStudent.objects.filter(
            student=child, status='Active'
        ).select_related('classroom', 'classroom__primary_teacher', 'classroom__age_group').first()
        current_classroom = current_enrollment.classroom if current_enrollment else child.classroom
        enrollment_history = ClassroomStudent.objects.filter(
            student=child
        ).select_related('classroom', 'classroom__age_group').order_by('-start_date', '-created_at')
        classrooms = Classroom.objects.filter(
            daycare=daycare, deleted_at__isnull=True).select_related('age_group').order_by('room_name')

        # 2. Parent & Family Details
        family_links = FamilyChild.objects.filter(
            student=child).select_related('family')
        families = [fl.family for fl in family_links]
        family_guardians = FamilyGuardian.objects.filter(
            family__in=families
        ).select_related('guardian', 'family', 'guardian__user').order_by('-is_primary', 'created_at')
        primary_guardian = family_guardians.filter(
            is_primary=True).first() or family_guardians.first()

        # 3. Emergency Contacts & Authorized Pickups
        emergency_contacts = StudentEmergencyContact.objects.filter(
            student=child)
        pickups = StudentPickup.objects.filter(student=child)

        # 4. Invoices & Payment Receipts (Billing)
        invoices = Invoice.objects.filter(
            Q(student=child) | Q(family__in=families)
        ).select_related('family', 'student').prefetch_related('items').order_by('-issue_date', '-created_at')
        payments = Payment.objects.filter(
            Q(student=child) | Q(family__in=families)
        ).select_related('invoice', 'family', 'student').order_by('-payment_date', '-created_at')

        total_invoiced = invoices.aggregate(total=Sum('total_amount'))[
            'total'] or Decimal('0.00')
        total_paid = payments.filter(status__iexact='COMPLETED').aggregate(
            total=Sum('amount'))['total'] or Decimal('0.00')
        balance_due = invoices.filter(status__in=['ISSUED', 'PARTIALLY_PAID', 'OVERDUE']).aggregate(
            total=Sum('balance_due'))['total'] or Decimal('0.00')
        subsidy = ChildSubsidyProfile.objects.filter(
            student=child, is_active=True).first()

        # 5. Daily Activity Reports
        all_reports = DailyReport.objects.filter(
            student=child
        ).select_related('teacher', 'classroom').prefetch_related('meals', 'naps', 'toileting').order_by('-report_date')
        today_report = all_reports.filter(
            report_date=timezone.now().date()).first()
        recent_reports = all_reports[:14]

        # 6. Incidents & Medical
        incident_reports = IncidentReport.objects.filter(
            student=child
        ).select_related('reporting_employee').order_by('-activity_date')

        # 7. Consent Forms
        consent_assignments = ConsentFormAssignment.objects.filter(
            student=child
        ).select_related('consent_form').order_by('-created_at')

        # 8. Attendance
        recent_attendance = StudentAttendance.objects.filter(
            student=child
        ).select_related('classroom').order_by('-attendance_date')[:30]
        total_days_attended = StudentAttendance.objects.filter(
            student=child,
            attendance_status__in=['PRESENT',
                                   'present', 'CHECKED_IN', 'checked_in']
        ).count()

        return render(request, self.template_name, {
            'child': child,
            'active_tab': tab,
            # Classroom
            'current_enrollment': current_enrollment,
            'current_classroom': current_classroom,
            'enrollment_history': enrollment_history,
            'classrooms': classrooms,
            # Family & Guardians
            'families': families,
            'family_guardians': family_guardians,
            'primary_guardian': primary_guardian,
            # Emergency & Pickups
            'emergency_contacts': emergency_contacts,
            'pickups': pickups,
            # Billing
            'invoices': invoices,
            'payments': payments,
            'total_invoiced': total_invoiced,
            'total_paid': total_paid,
            'balance_due': balance_due,
            'subsidy': subsidy,
            # Reports & Medical
            'recent_reports': recent_reports,
            'today_report': today_report,
            'incident_reports': incident_reports,
            'consent_assignments': consent_assignments,
            # Attendance
            'recent_attendance': recent_attendance,
            'total_days_attended': total_days_attended,
        })

    def post(self, request, pk):
        if request.user.is_superuser:
            child = get_object_or_404(Student, pk=pk)
            daycare = child.daycare
        else:
            daycare = get_user_daycare(request.user)
            child = get_object_or_404(Student, pk=pk, daycare=daycare)
        action = request.POST.get('action')

        if action == 'update_personal':
            child.first_name = request.POST.get(
                'first_name', child.first_name).strip()
            child.last_name = request.POST.get(
                'last_name', child.last_name).strip()
            child.preferred_name = request.POST.get(
                'preferred_name', child.preferred_name).strip()
            child.admission_number = request.POST.get(
                'admission_number', child.admission_number).strip()
            dob = request.POST.get('date_of_birth')
            if dob:
                child.date_of_birth = dob
            child.gender = request.POST.get('gender', child.gender)
            child.language = request.POST.get(
                'language', child.language).strip()
            # Medical
            child.allergies = request.POST.get(
                'allergies', child.allergies).strip()
            child.medical_conditions = request.POST.get(
                'medical_conditions', child.medical_conditions).strip()
            child.medication = request.POST.get(
                'medication', child.medication).strip()
            child.dietary_restrictions = request.POST.get(
                'dietary_restrictions', child.dietary_restrictions).strip()
            child.special_needs = request.POST.get(
                'special_needs', child.special_needs).strip()
            child.doctor_name = request.POST.get(
                'doctor_name', child.doctor_name).strip()
            child.doctor_phone = request.POST.get(
                'doctor_phone', child.doctor_phone).strip()
            child.hospital_name = request.POST.get(
                'hospital_name', child.hospital_name).strip()
            child.save()
            messages.success(
                request, "Child profile and medical information updated successfully.")

        elif action == 'change_classroom':
            room_id = request.POST.get('classroom_id')
            if room_id:
                new_room = get_object_or_404(
                    Classroom, pk=room_id, daycare=daycare)
                # Transfer previous active enrollments
                ClassroomStudent.objects.filter(student=child, status='Active').exclude(classroom=new_room).update(
                    status='Transferred',
                    end_date=timezone.now().date()
                )
                enrollment, created = ClassroomStudent.objects.get_or_create(
                    student=child,
                    classroom=new_room,
                    defaults={'status': 'Active',
                              'start_date': timezone.now().date()}
                )
                if not created:
                    enrollment.status = 'Active'
                    enrollment.end_date = None
                    enrollment.save()
                messages.success(
                    request, f"Assigned to classroom '{new_room.room_name}' successfully.")
            else:
                ClassroomStudent.objects.filter(student=child, status='Active').update(
                    status='Transferred',
                    end_date=timezone.now().date()
                )
                messages.success(request, "Classroom unassigned.")

        elif action == 'add_guardian':
            first_name = request.POST.get('first_name', '').strip()
            last_name = request.POST.get('last_name', '').strip()
            relationship = request.POST.get('relationship', 'Guardian').strip()
            phone = request.POST.get('phone', '').strip()
            email = request.POST.get('email', '').strip()
            is_primary = request.POST.get(
                'is_primary') == 'on' or request.POST.get('is_primary') == 'true'

            if first_name and last_name:
                # Find or create child family
                fc = FamilyChild.objects.filter(student=child).first()
                if fc:
                    family = fc.family
                else:
                    family = Family.objects.create(
                        daycare=daycare,
                        family_name=f"{last_name} Family",
                        primary_phone=phone,
                        primary_email=email,
                        status='Active'
                    )
                    FamilyChild.objects.create(family=family, student=child)

                guardian = Guardian.objects.create(
                    daycare=daycare,
                    first_name=first_name,
                    last_name=last_name,
                    email=email,
                    phone=phone,
                    status='Active'
                )
                if is_primary:
                    FamilyGuardian.objects.filter(
                        family=family).update(is_primary=False)
                FamilyGuardian.objects.create(
                    family=family,
                    guardian=guardian,
                    relationship=relationship,
                    is_primary=is_primary,
                    status='Active'
                )
                messages.success(
                    request, f"Parent/Guardian '{first_name} {last_name}' added to {family.family_name}.")

        elif action == 'add_contact':
            name = request.POST.get('contact_name', '').strip()
            relation = request.POST.get('relation', '').strip()
            phone = request.POST.get('phone', '').strip()
            if name:
                StudentEmergencyContact.objects.create(
                    student=child,
                    name=name,
                    relationship=relation,
                    phone_number=phone
                )
                messages.success(request, f"Emergency contact '{name}' added.")

        elif action == 'add_pickup':
            name = request.POST.get('pickup_name', '').strip()
            relation = request.POST.get('relation', '').strip()
            phone = request.POST.get('phone', '').strip()
            if name:
                fc = FamilyChild.objects.filter(student=child).first()
                StudentPickup.objects.create(
                    daycare=daycare,
                    family=fc.family if fc else None,
                    student=child,
                    name=name,
                    relationship=relation,
                    phone=phone,
                    authorization_status='APPROVED'
                )
                messages.success(
                    request, f"Authorized pickup person '{name}' added.")

        elif action == 'record_attendance':
            status_val = request.POST.get(
                'attendance_status', 'PRESENT').upper()
            att_date = request.POST.get(
                'attendance_date') or timezone.now().date()
            check_in = request.POST.get('check_in_time') or (
                timezone.now().strftime('%H:%M:%S') if status_val == 'PRESENT' else None)
            cur_room = child.classroom
            att, created = StudentAttendance.objects.get_or_create(
                student=child,
                attendance_date=att_date,
                defaults={
                    'daycare': daycare,
                    'classroom': cur_room,
                    'attendance_status': status_val,
                    'check_in_time': check_in,
                }
            )
            if not created:
                att.attendance_status = status_val
                if check_in:
                    att.check_in_time = check_in
                att.save()
            messages.success(
                request, f"Attendance for {att_date} recorded as {status_val}.")

        elif action == 'create_invoice':
            desc = request.POST.get('invoice_description', 'Monthly Childcare Tuition').strip(
            ) or 'Monthly Childcare Tuition'
            amount_val = request.POST.get('amount') or '1150.00'
            try:
                subtotal = Decimal(str(amount_val))
            except Exception:
                subtotal = Decimal('1150.00')

            apply_cwelcc = request.POST.get('apply_cwelcc') in [
                'true', 'on', '1']
            if apply_cwelcc:
                discount = (subtotal * Decimal('0.5275')
                            ).quantize(Decimal('0.01'))
                total_amount = max(Decimal('0.00'), subtotal - discount)
            else:
                discount = Decimal('0.00')
                total_amount = subtotal

            fc = FamilyChild.objects.filter(student=child).first()
            family = fc.family if fc else None
            due_date = request.POST.get('due_date') or (
                timezone.now().date() + timezone.timedelta(days=14))
            inv_num = f"INV-{timezone.now().strftime('%Y%m')}-{uuid.uuid4().hex[:4].upper()}"

            inv = Invoice.objects.create(
                daycare=daycare,
                family=family,
                student=child,
                invoice_number=inv_num,
                invoice_type='STANDARD',
                issue_date=timezone.now().date(),
                due_date=due_date,
                subtotal=subtotal,
                discount=discount,
                discount_total=discount,
                total_amount=total_amount,
                amount_paid=Decimal('0.00'),
                balance_due=total_amount,
                status='ISSUED',
                currency='CAD',
                notes=desc
            )
            InvoiceItem.objects.create(
                invoice=inv,
                description=desc,
                quantity=1,
                unit_price=subtotal,
                subtotal=subtotal,
                total=subtotal
            )
            if apply_cwelcc and discount > 0:
                InvoiceItem.objects.create(
                    invoice=inv,
                    description='CWELCC 52.75% Provincial Fee Reduction',
                    quantity=1,
                    unit_price=-discount,
                    subtotal=-discount,
                    total=-discount
                )
            messages.success(
                request, f"Invoice '{inv.invoice_number}' created and attached to {child.first_name} successfully.")
            return redirect(f"{request.path}?tab=billing")

        elif action == 'record_payment':
            inv_id = request.POST.get('invoice_id')
            inv = get_object_or_404(Invoice, pk=inv_id, daycare=daycare)
            amount_val = request.POST.get('amount') or str(inv.balance_due)
            try:
                pay_amount = Decimal(str(amount_val))
            except Exception:
                pay_amount = inv.balance_due

            pay_method = request.POST.get('payment_method', 'ETRANSFER')
            txn_ref = request.POST.get(
                'transaction_reference') or f"TXN-{uuid.uuid4().hex[:8].upper()}"
            payer_name = request.POST.get('payer_name') or (
                inv.family.family_name if inv.family else f"{child.first_name}'s Parent")
            pay_date = request.POST.get(
                'payment_date') or timezone.now().date()

            receipt_num = f"REC-{timezone.now().strftime('%Y%m')}-{uuid.uuid4().hex[:4].upper()}"
            Payment.objects.create(
                daycare=daycare,
                invoice=inv,
                family=inv.family,
                student=child,
                receipt_number=receipt_num,
                amount=pay_amount,
                currency='CAD',
                payment_date=pay_date,
                payment_method=pay_method,
                status='COMPLETED',
                transaction_reference=txn_ref,
                payer_name=payer_name,
                notes=request.POST.get('notes', 'Tuition payment recorded')
            )

            inv.amount_paid = inv.amount_paid + pay_amount
            inv.balance_due = max(
                Decimal('0.00'), inv.total_amount - inv.amount_paid)
            if inv.balance_due <= Decimal('0.00'):
                inv.status = 'PAID'
            else:
                inv.status = 'PARTIALLY_PAID'
            inv.save()

            messages.success(
                request, f"Payment of ${pay_amount:.2f} recorded! Receipt '{receipt_num}' generated.")
            return redirect(f"{request.path}?tab=billing")

        elif action == 'activate_guardian_login':
            guardian_id = request.POST.get('guardian_id')
            guardian = get_object_or_404(Guardian, pk=guardian_id, daycare=daycare)
            temp_password = request.POST.get('password', '').strip() or 'Parent2026!'

            login_email = (guardian.email or '').strip()
            username = login_email if login_email else f"guardian_{str(guardian.id)[:8]}"

            user = guardian.user
            if not user and login_email:
                user = User.objects.filter(email__iexact=login_email).first()
            if not user:
                user = User.objects.filter(username__iexact=username).first()

            if not user:
                user = User.objects.create(
                    username=username,
                    email=login_email,
                    first_name=guardian.first_name,
                    last_name=guardian.last_name,
                    daycare=daycare,
                    is_staff=False,
                    is_active=True
                )
            else:
                user.is_active = True
                if login_email and not user.email:
                    user.email = login_email
                if not user.first_name:
                    user.first_name = guardian.first_name
                if not user.last_name:
                    user.last_name = guardian.last_name

            user.set_password(temp_password)
            user.save()

            guardian.user = user
            guardian.status = 'Active'
            guardian.save()

            if login_email:
                GuardianInvitation.objects.filter(
                    email__iexact=login_email,
                    daycare=daycare,
                    status='pending'
                ).update(status='accepted', updated_at=timezone.now())

            messages.success(
                request,
                f"Parent login for {guardian.full_name} is active! Username: {user.username} | Temporary Password: {temp_password}"
            )
            return redirect(f"{request.path}?tab=family")

        elif action == 'invite_guardian':
            guardian_id = request.POST.get('guardian_id')
            guardian = get_object_or_404(Guardian, pk=guardian_id, daycare=daycare)
            email = request.POST.get('email', '').strip() or (guardian.email or '').strip()

            if not email:
                messages.error(request, f"Please specify an email address for {guardian.full_name} to generate an invite.")
                return redirect(f"{request.path}?tab=family")

            token = uuid.uuid4().hex
            invitation = GuardianInvitation.objects.create(
                daycare=daycare,
                student=child,
                invited_by=request.user,
                email=email,
                relationship=request.POST.get('relationship', 'Parent'),
                token=token,
                status='pending',
                expires_at=timezone.now() + timezone.timedelta(days=14)
            )

            activate_url = request.build_absolute_uri(reverse('family_activate_token', kwargs={'token': token}))
            messages.success(
                request,
                f"Parent invitation generated for {guardian.full_name}! Activation Link: {activate_url}"
            )
            return redirect(f"{request.path}?tab=family")

        elif action == 'reset_guardian_password':
            guardian_id = request.POST.get('guardian_id')
            guardian = get_object_or_404(Guardian, pk=guardian_id, daycare=daycare)
            new_password = request.POST.get('password', '').strip() or 'Parent2026!'
            tab = request.POST.get('tab', 'overview')

            login_email = (guardian.email or '').strip()
            username = login_email if login_email else f"guardian_{str(guardian.id)[:8]}"

            user = guardian.user
            if not user and login_email:
                user = User.objects.filter(email__iexact=login_email).first()
            if not user:
                user = User.objects.filter(username__iexact=username).first()

            if not user:
                user = User.objects.create(
                    username=username,
                    email=login_email,
                    first_name=guardian.first_name,
                    last_name=guardian.last_name,
                    daycare=daycare,
                    is_staff=False,
                    is_active=True
                )
            else:
                user.is_active = True
                if login_email and not user.email:
                    user.email = login_email
                if not user.first_name:
                    user.first_name = guardian.first_name
                if not user.last_name:
                    user.last_name = guardian.last_name

            user.set_password(new_password)
            user.save()

            guardian.user = user
            guardian.status = 'Active'
            guardian.save()

            if login_email:
                GuardianInvitation.objects.filter(
                    email__iexact=login_email,
                    daycare=daycare,
                    status='pending'
                ).update(status='accepted', updated_at=timezone.now())

            messages.success(
                request,
                f"Password for {guardian.full_name} ({user.username}) set successfully to '{new_password}'! Portal login is now active."
            )
            return redirect(f"{request.path}?tab={tab}")

        return redirect(f"{request.path}?tab={request.POST.get('tab', 'overview')}")


class AdmissionsListView(StaffRequiredMixin, View):
    template_name = 'children/admissions.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        status_filter = request.GET.get('status', 'all')
        qs = RegistrationApplication.objects.filter(daycare=daycare)

        total_count = qs.count()
        pending_count = qs.filter(status__in=['submitted', 'draft', 'pending']).count()
        approved_count = qs.filter(status='approved').count()
        waitlisted_count = qs.filter(status='waitlisted').count()
        rejected_count = qs.filter(status='rejected').count()

        if status_filter == 'pending':
            qs = qs.filter(status__in=['submitted', 'draft', 'pending'])
        elif status_filter == 'approved':
            qs = qs.filter(status='approved')
        elif status_filter == 'waitlisted':
            qs = qs.filter(status='waitlisted')
        elif status_filter == 'rejected':
            qs = qs.filter(status='rejected')

        applications = qs.order_by('-submitted_at', '-created_at')

        return render(request, self.template_name, {
            'applications': applications,
            'status_filter': status_filter,
            'total_count': total_count,
            'pending_count': pending_count,
            'approved_count': approved_count,
            'waitlisted_count': waitlisted_count,
            'rejected_count': rejected_count,
        })


class AdmissionDetailView(StaffRequiredMixin, View):
    template_name = 'children/admission_detail.html'

    def get(self, request, pk):
        daycare = get_user_daycare(request.user)
        app = get_object_or_404(RegistrationApplication, pk=pk, daycare=daycare)
        app_data = app.application_data or {}

        # 1. Classrooms and Capacity / Available Seats
        classrooms = Classroom.objects.filter(daycare=daycare, deleted_at__isnull=True).select_related('age_group', 'primary_teacher')
        classroom_data = []
        child_age_months = app.age_in_months

        for room in classrooms:
            enrolled_count = ClassroomStudent.objects.filter(classroom=room, status='Active').count()
            capacity = room.capacity or 15
            available_seats = max(0, capacity - enrolled_count)
            is_matching_age = False
            if room.age_group and child_age_months is not None:
                if room.age_group.min_age_months <= child_age_months <= room.age_group.max_age_months:
                    is_matching_age = True

            classroom_data.append({
                'room': room,
                'enrolled_count': enrolled_count,
                'capacity': capacity,
                'available_seats': available_seats,
                'is_full': available_seats == 0,
                'is_matching_age': is_matching_age,
            })

        # 2. Fee Structures
        fee_structures = FeeStructure.objects.filter(daycare=daycare, is_active=True).order_by('name')
        reg_fee = fee_structures.filter(fee_type='REGISTRATION').first()
        tuition_fees = fee_structures.filter(fee_type__in=['MONTHLY', 'WEEKLY'])

        # 3. Check if already waitlisted
        waitlist_entry = WaitlistEntry.objects.filter(daycare=daycare, application=app).first()

        return render(request, self.template_name, {
            'app': app,
            'app_data': app_data,
            'classroom_data': classroom_data,
            'fee_structures': fee_structures,
            'reg_fee': reg_fee,
            'tuition_fees': tuition_fees,
            'waitlist_entry': waitlist_entry,
        })

    def post(self, request, pk):
        daycare = get_user_daycare(request.user)
        app = get_object_or_404(RegistrationApplication, pk=pk, daycare=daycare)
        action = request.POST.get('action')

        if action == 'approve_and_enroll':
            classroom_id = request.POST.get('classroom_id')
            classroom = get_object_or_404(Classroom, pk=classroom_id, daycare=daycare) if classroom_id else None
            enrollment_date = request.POST.get('enrollment_date') or app.preferred_start_date or timezone.now().date()

            # 1. Create or get Family
            guardian_fname = app.parent_first_name
            guardian_lname = app.parent_last_name
            guardian_phone = app.parent_phone
            guardian_email = app.parent_email
            guardian_address = (app.application_data or {}).get('parent_address', '') or ''
            guardian_relation = (app.application_data or {}).get('parent_relationship', 'Parent')

            family_name = f"{guardian_lname or app.child_last_name} Family" if (guardian_lname or app.child_last_name) else "Enrolled Family"
            family, _ = Family.objects.get_or_create(
                daycare=daycare,
                family_name=family_name,
                defaults={
                    'primary_phone': guardian_phone,
                    'primary_email': guardian_email,
                    'address': guardian_address,
                    'status': 'Active'
                }
            )

            # 2. Create or link Guardian
            g_obj = None
            if guardian_fname or guardian_phone or guardian_email:
                g_obj, _ = Guardian.objects.get_or_create(
                    daycare=daycare,
                    first_name=guardian_fname or 'Parent',
                    last_name=guardian_lname or app.child_last_name,
                    defaults={
                        'phone': guardian_phone,
                        'email': guardian_email or None,
                        'status': 'Active'
                    }
                )
                FamilyGuardian.objects.get_or_create(
                    family=family,
                    guardian=g_obj,
                    defaults={'relationship': guardian_relation or 'Parent', 'is_primary': True, 'status': 'Active'}
                )

            # 3. Create Student (Child)
            student = Student.objects.create(
                daycare=daycare,
                first_name=app.child_first_name,
                last_name=app.child_last_name,
                dob=app.date_of_birth or None,
                gender=app.gender,
                joining_date=enrollment_date,
                admission_date=enrollment_date,
                medical_notes=app.medical_notes,
                dietary_restrictions=app.dietary_restrictions,
                doctor_name=app.doctor_name,
                doctor_phone=app.doctor_phone,
                status='Active'
            )
            FamilyChild.objects.get_or_create(family=family, student=student)

            # Link Guardian as authorized pickup if available
            if g_obj:
                StudentPickup.objects.get_or_create(
                    daycare=daycare,
                    student=student,
                    name=f"{g_obj.first_name} {g_obj.last_name}".strip(),
                    defaults={
                        'family': family,
                        'relationship': guardian_relation or 'Parent',
                        'phone': guardian_phone or '',
                        'email': guardian_email or None,
                        'authorization_status': 'ACTIVE',
                        'status': 'Active',
                        'approval_status': 'Approved'
                    }
                )

            # 4. Emergency contact & Authorized Pickup
            em_name = app.emergency_contact_name
            em_phone = app.emergency_contact_phone
            em_relation = app.emergency_contact_relation
            if em_name and em_phone:
                StudentEmergencyContact.objects.create(
                    student=student,
                    name=em_name,
                    relationship=em_relation or 'Emergency Contact',
                    mobile=em_phone,
                    is_primary=True
                )
                StudentPickup.objects.get_or_create(
                    daycare=daycare,
                    student=student,
                    name=em_name,
                    defaults={
                        'family': family,
                        'relationship': em_relation or 'Emergency Contact',
                        'phone': em_phone,
                        'authorization_status': 'ACTIVE',
                        'status': 'Active',
                        'approval_status': 'Approved'
                    }
                )

            # 5. Classroom Assignment
            if classroom:
                ClassroomStudent.objects.create(
                    student=student,
                    classroom=classroom,
                    status='Active',
                    start_date=enrollment_date
                )

            # 6. Assign Fee Structure & Attach Initial Invoice
            reg_fee_amount = Decimal(str(request.POST.get('reg_fee_amount') or '0')) if request.POST.get('reg_fee_amount') else Decimal('0')
            tuition_fee_amount = Decimal(str(request.POST.get('tuition_fee_amount') or '0')) if request.POST.get('tuition_fee_amount') else Decimal('0')
            deposit_amount = Decimal(str(request.POST.get('deposit_amount') or '0')) if request.POST.get('deposit_amount') else Decimal('0')
            tuition_desc = request.POST.get('tuition_description') or "Monthly Childcare Tuition Services"
            apply_cwelcc = request.POST.get('apply_cwelcc') in ['true', 'on', '1']

            discount = Decimal('0.00')
            if apply_cwelcc and tuition_fee_amount > 0:
                discount = (tuition_fee_amount * Decimal('0.5275')).quantize(Decimal('0.01'))
                ChildSubsidyProfile.objects.update_or_create(
                    student=student,
                    defaults={
                        'daycare': daycare,
                        'family': family,
                        'program_name': 'CWELCC',
                        'subsidy_rate': Decimal('52.75'),
                        'parent_co_pay_amount': tuition_fee_amount - discount,
                        'effective_from': enrollment_date,
                        'is_active': True,
                        'notes': 'CWELCC 52.75% provincial childcare fee reduction'
                    }
                )

            total_invoice_amount = max(Decimal('0.00'), reg_fee_amount + tuition_fee_amount + deposit_amount - discount)

            if total_invoice_amount > 0:
                inv_number = f"INV-{timezone.now().strftime('%Y%m')}-{uuid.uuid4().hex[:4].upper()}"
                invoice_obj = Invoice.objects.create(
                    daycare=daycare,
                    family=family,
                    student=student,
                    invoice_number=inv_number,
                    issue_date=timezone.now().date(),
                    due_date=enrollment_date,
                    total_amount=total_invoice_amount,
                    balance_due=total_invoice_amount,
                    status='ISSUED',
                    notes=f"Enrollment & Admissions Statement for {student.first_name} {student.last_name}"
                )
                if reg_fee_amount > 0:
                    InvoiceItem.objects.create(
                        invoice=invoice_obj,
                        description="Registration & Supplies Fee",
                        quantity=1,
                        unit_price=reg_fee_amount,
                        subtotal=reg_fee_amount,
                        total=reg_fee_amount
                    )
                if tuition_fee_amount > 0:
                    InvoiceItem.objects.create(
                        invoice=invoice_obj,
                        description=tuition_desc,
                        quantity=1,
                        unit_price=tuition_fee_amount,
                        subtotal=tuition_fee_amount,
                        total=tuition_fee_amount
                    )
                if deposit_amount > 0:
                    InvoiceItem.objects.create(
                        invoice=invoice_obj,
                        description="Security / Enrollment Deposit",
                        quantity=1,
                        unit_price=deposit_amount,
                        subtotal=deposit_amount,
                        total=deposit_amount
                    )
                if apply_cwelcc and discount > 0:
                    InvoiceItem.objects.create(
                        invoice=invoice_obj,
                        description="CWELCC 52.75% Provincial Fee Reduction",
                        quantity=1,
                        unit_price=-discount,
                        subtotal=-discount,
                        total=-discount
                    )

                # Payment Option
                payment_action = request.POST.get('payment_action')
                amount_paid_str = request.POST.get('amount_paid') or '0'
                try:
                    amount_paid = Decimal(str(amount_paid_str))
                except Exception:
                    amount_paid = Decimal('0')

                if payment_action == 'pay_now' and amount_paid > 0:
                    pay_method = request.POST.get('payment_method', 'ETRANSFER')
                    receipt_num = f"REC-{timezone.now().strftime('%Y%m')}-{uuid.uuid4().hex[:4].upper()}"
                    txn_ref = request.POST.get('transaction_reference') or f"TXN-{uuid.uuid4().hex[:8].upper()}"
                    payer_name = request.POST.get('payer_name') or f"{guardian_fname} {guardian_lname}"

                    Payment.objects.create(
                        daycare=daycare,
                        invoice=invoice_obj,
                        family=family,
                        student=student,
                        receipt_number=receipt_num,
                        amount=amount_paid,
                        currency='CAD',
                        payment_date=timezone.now().date(),
                        payment_method=pay_method,
                        status='COMPLETED',
                        transaction_reference=txn_ref,
                        payer_name=payer_name,
                        notes='Initial child enrollment fee receipt'
                    )
                    invoice_obj.amount_paid = amount_paid
                    invoice_obj.balance_due = max(Decimal('0.00'), total_invoice_amount - amount_paid)
                    if invoice_obj.balance_due == Decimal('0.00'):
                        invoice_obj.status = 'PAID'
                    else:
                        invoice_obj.status = 'PARTIALLY_PAID'
                    invoice_obj.save()

            # 7. Update Application Status to Approved
            app.status = 'approved'
            app_data = app.application_data or {}
            app_data['enrolled_student_id'] = str(student.id)
            app_data['enrolled_date'] = str(enrollment_date)
            app_data['assigned_classroom'] = classroom.room_name if classroom else 'Unassigned'
            app.application_data = app_data
            app.save()

            messages.success(request, f"Application approved! Child '{student.first_name} {student.last_name}' is now enrolled in '{classroom.room_name if classroom else 'Center'}', fee structures assigned, and active for attendance.")
            return redirect(f"/daycare/children/{student.id}/?tab=billing")

        elif action == 'waitlist':
            priority = int(request.POST.get('priority') or 2)
            notes = request.POST.get('notes', '').strip()
            target_start_date = request.POST.get('target_start_date') or app.preferred_start_date or timezone.now().date()

            WaitlistEntry.objects.create(
                daycare=daycare,
                application=app,
                child_first_name=app.child_first_name,
                child_last_name=app.child_last_name,
                child_dob=app.date_of_birth or None,
                applicant_name=app.applicant_name,
                applicant_email=app.applicant_email,
                applicant_phone=app.applicant_phone,
                requested_start_date=target_start_date,
                preferred_program=app.program_interest,
                priority=priority,
                waitlist_date=timezone.now(),
                status='Waiting',
                notes=notes,
                created_at=timezone.now(),
                updated_at=timezone.now()
            )
            app.status = 'waitlisted'
            app.save()

            messages.success(request, f"Application for '{app.child_name}' has been placed on the priority waitlist.")
            return redirect('daycare_waitlist')

        elif action == 'reject':
            reason = request.POST.get('reason', '').strip()
            app.status = 'rejected'
            app_data = app.application_data or {}
            app_data['rejection_reason'] = reason
            app.application_data = app_data
            app.save()

            messages.info(request, f"Application for '{app.child_name}' was declined. Decision recorded.")
            return redirect('daycare_admissions')

        return redirect('daycare_admissions')


class WaitlistListView(StaffRequiredMixin, View):
    template_name = 'children/waitlist.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        waitlist = WaitlistEntry.objects.filter(
            daycare=daycare).order_by('priority', '-created_at')
        return render(request, self.template_name, {'waitlist': waitlist})


class FamilyListView(StaffRequiredMixin, View):
    template_name = 'daycare/families/list.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        query = request.GET.get('q', '').strip()
        status_filter = request.GET.get('status', 'active').strip()

        families_qs = Family.objects.filter(daycare=daycare).prefetch_related(
            'family_children__student', 'family_guardians__guardian'
        ).order_by('family_name')

        if query:
            families_qs = families_qs.filter(
                Q(family_name__icontains=query) |
                Q(primary_contact__icontains=query) |
                Q(primary_email__icontains=query) |
                Q(primary_phone__icontains=query)
            )
        if status_filter and status_filter != 'all':
            families_qs = families_qs.filter(status__iexact=status_filter)

        return render(request, self.template_name, {
            'families': families_qs,
            'q': query,
            'status': status_filter,
        })


class FamilyCreateView(StaffRequiredMixin, View):
    template_name = 'daycare/families/form.html'

    def get(self, request):
        daycare = get_user_daycare(request.user)
        return render(request, self.template_name, {
            'daycare': daycare,
            'next_action': request.GET.get('next', ''),
        })

    def post(self, request):
        daycare = get_user_daycare(request.user)
        family_name = request.POST.get('family_name', '').strip()
        guardian_first = request.POST.get('guardian_first_name', '').strip()
        guardian_last = request.POST.get('guardian_last_name', '').strip()
        relationship = request.POST.get('guardian_relationship', 'Parent').strip()
        primary_phone = request.POST.get('primary_phone', '').strip()
        secondary_phone = request.POST.get('secondary_phone', '').strip()
        primary_email = request.POST.get('primary_email', '').strip()
        address = request.POST.get('address', '').strip()
        notes = request.POST.get('notes', '').strip()
        status = request.POST.get('status', 'ACTIVE').strip() or 'ACTIVE'
        submit_mode = request.POST.get('submit_mode', 'save_and_add_child')
        next_url = request.POST.get('next', '').strip()

        if not family_name and guardian_last:
            family_name = f"{guardian_last} Family"

        if not family_name:
            messages.error(request, "Family Name (or Guardian Last Name) is required.")
            return redirect('daycare_family_new')

        primary_contact = f"{guardian_first} {guardian_last}".strip() or family_name

        family = Family.objects.create(
            daycare=daycare,
            family_name=family_name,
            primary_contact=primary_contact,
            primary_phone=primary_phone,
            secondary_phone=secondary_phone,
            primary_email=primary_email,
            address=address,
            notes=notes,
            status=status,
        )

        if guardian_first or guardian_last or primary_email or primary_phone:
            g_obj = Guardian.objects.create(
                daycare=daycare,
                first_name=guardian_first or family_name.split()[0],
                last_name=guardian_last or 'Family',
                phone=primary_phone,
                email=primary_email or None,
                status='Active',
            )
            FamilyGuardian.objects.create(
                family=family,
                guardian=g_obj,
                relationship=relationship,
                is_primary=True,
                status='Active',
            )

        if next_url and next_url.startswith('/'):
            if 'children/new' in next_url:
                messages.success(request, f"Family '{family.family_name}' created! Now add a child to this family.")
                return redirect(f"{reverse('daycare_child_new')}?family_id={family.id}")
            messages.success(request, f"Family '{family.family_name}' created successfully.")
            return redirect(next_url)

        if submit_mode == 'save_and_add_child':
            messages.success(request, f"Family '{family.family_name}' created! Now add a child to this family.")
            return redirect(f"{reverse('daycare_child_new')}?family_id={family.id}")

        messages.success(request, f"Family '{family.family_name}' created successfully.")
        return redirect('daycare_family_detail', pk=family.id)


class FamilyDetailView(StaffRequiredMixin, View):
    template_name = 'daycare/families/detail.html'

    @staticmethod
    def _parse_address(address_str):
        parts = [p.strip() for p in (address_str or '').split(',')]
        return {
            'street': parts[0] if len(parts) > 0 else '',
            'city': parts[1] if len(parts) > 1 else '',
            'province': parts[2] if len(parts) > 2 else '',
            'postal_code': parts[3] if len(parts) > 3 else '',
        }

    @staticmethod
    def _build_address(street, city, province, postal_code):
        parts = [p.strip() for p in (street, city, province, postal_code) if p and p.strip()]
        return ', '.join(parts)

    @staticmethod
    def _parse_child_notes(notes_str):
        program_val = 'Daycare'
        school_val = 'Not in school'
        school_name_val = ''
        for line in (notes_str or '').splitlines():
            clean = line.strip()
            if clean.startswith('Program:'):
                program_val = clean.split(':', 1)[1].strip() or 'Daycare'
            elif clean.startswith('School:'):
                school_val = clean.split(':', 1)[1].strip() or 'Not in school'
            elif clean.startswith('SchoolName:'):
                school_name_val = clean.split(':', 1)[1].strip()
        return {'program': program_val, 'school': school_val, 'school_name': school_name_val}

    @staticmethod
    def _build_child_notes(program_val, school_val, school_name_val=''):
        parts = []
        if program_val:
            parts.append(f"Program: {program_val}")
        if school_val:
            parts.append(f"School: {school_val}")
        if school_name_val:
            parts.append(f"SchoolName: {school_name_val}")
        return '\n'.join(parts)

    def _upsert_parent(self, family, daycare, data, role):
        first_name = data.get('first_name', '').strip()
        last_name = data.get('last_name', '').strip() or family.family_name.replace(' Family', '').strip()
        home_phone = data.get('home_phone', '').strip()
        cell_phone = data.get('cell_phone', '').strip()
        email = data.get('email', '').strip() or None
        street = data.get('street_address', '').strip()
        city = data.get('city', '').strip()
        province = data.get('province', '').strip()
        postal_code = data.get('postal_code', '').strip()

        existing_fg = FamilyGuardian.objects.filter(
            family=family, relationship__iexact=role
        ).select_related('guardian').first()

        phone_val = cell_phone or home_phone
        if existing_fg and existing_fg.guardian:
            g = existing_fg.guardian
            if first_name:
                g.first_name = first_name
            if last_name:
                g.last_name = last_name
            if phone_val:
                g.phone = phone_val
            if email and not Guardian.objects.filter(email=email).exclude(pk=g.pk).exists():
                g.email = email
            g.save()
        else:
            if email and Guardian.objects.filter(email=email).exists():
                g = Guardian.objects.filter(email=email).first()
            else:
                g = Guardian.objects.create(
                    daycare=daycare,
                    first_name=first_name or role,
                    last_name=last_name or family.family_name,
                    phone=phone_val,
                    email=email,
                    status='Active',
                )
            FamilyGuardian.objects.create(
                family=family,
                guardian=g,
                relationship=role,
                is_primary=(not FamilyGuardian.objects.filter(family=family, is_primary=True).exists()),
                status='Active',
            )

        # Keep household summary fields synchronized
        full_contact = f"{first_name} {last_name}".strip()
        if full_contact and (not family.primary_contact or family.primary_contact == family.family_name):
            family.primary_contact = full_contact
        if cell_phone:
            family.primary_phone = cell_phone
        if home_phone:
            family.secondary_phone = home_phone
        if email and not family.primary_email:
            family.primary_email = email
        built_addr = self._build_address(street, city, province, postal_code)
        if built_addr:
            family.address = built_addr
        family.save()

    def get(self, request, pk):
        daycare = get_user_daycare(request.user)
        family = get_object_or_404(Family, pk=pk, daycare=daycare)
        all_families = Family.objects.filter(daycare=daycare).order_by('family_name')
        family_children = FamilyChild.objects.filter(
            family=family, student__deleted_at__isnull=True
        ).select_related('student').order_by('student__first_name')
        family_guardians = list(
            FamilyGuardian.objects.filter(family=family)
            .select_related('guardian')
            .order_by('-is_primary', 'created_at')
        )

        mother_fg = next((fg for fg in family_guardians if (fg.relationship or '').lower() == 'mother'), None)
        father_fg = next((fg for fg in family_guardians if (fg.relationship or '').lower() == 'father'), None)
        emergency_contacts = [
            fg for fg in family_guardians
            if (fg.relationship or '').lower() not in ('mother', 'father')
        ]

        invoices = Invoice.objects.filter(family=family).order_by('-issue_date')[:15]
        balance_due = Invoice.objects.filter(
            family=family
        ).exclude(status__in=['PAID', 'VOID', 'CANCELLED']).aggregate(
            total=Sum('balance_due')
        )['total'] or Decimal('0.00')

        active_tab = request.GET.get('tab', '').strip().lower()
        child_subtab = request.GET.get('subtab', 'profile').strip().lower()
        valid_subtabs = (
            'profile', 'room', 'enrolment', 'fees',
            'subsidy', 'medical', 'checklist', 'schedule', 'reports'
        )
        if child_subtab not in valid_subtabs:
            child_subtab = 'profile'

        account_number = str(family.id.int)[:8]
        addr_parts = self._parse_address(family.address)
        programs = list(
            Program.objects.filter(daycare=daycare, deleted_at__isnull=True).order_by('sort_order', 'name')
        )
        classrooms = list(
            Classroom.objects.filter(daycare=daycare, deleted_at__isnull=True).order_by('room_name')
        )
        open_panel = request.GET.get('panel', '').strip().lower()

        children_data = []
        valid_child_tabs = []
        for fc in family_children:
            stu = fc.student
            tab_key = f"child-{stu.id}".lower()
            valid_child_tabs.append(tab_key)
            parsed_notes = self._parse_child_notes(stu.administrative_notes)
            children_data.append({
                'student': stu,
                'tab_key': tab_key,
                'program_name': parsed_notes['program'],
                'school_status': parsed_notes['school'],
                'school_name': parsed_notes['school_name'],
                'classroom': stu.classroom,
                'subsidies': list(ChildSubsidyProfile.objects.filter(student=stu, is_active=True)),
                'consents': list(ConsentFormAssignment.objects.filter(student=stu).select_related('consent_form')[:10]),
                'daily_reports': list(DailyReport.objects.filter(student=stu).order_by('-report_date')[:5]),
            })

        if active_tab not in ('overview', 'mother', 'father', 'emergency', 'notes', 'reports') and active_tab not in valid_child_tabs:
            active_tab = 'mother' if mother_fg or not children_data else 'overview'

        return render(request, self.template_name, {
            'family': family,
            'all_families': all_families,
            'family_children': family_children,
            'children_data': children_data,
            'family_guardians': family_guardians,
            'mother_fg': mother_fg,
            'father_fg': father_fg,
            'emergency_contacts': emergency_contacts,
            'invoices': invoices,
            'balance_due': balance_due,
            'account_number': account_number,
            'addr_parts': addr_parts,
            'active_tab': active_tab,
            'child_subtab': child_subtab,
            'programs': programs,
            'classrooms': classrooms,
            'open_panel': open_panel,
        })

    def post(self, request, pk):
        daycare = get_user_daycare(request.user)
        family = get_object_or_404(Family, pk=pk, daycare=daycare)
        action = request.POST.get('action', '').strip()
        active_tab = request.POST.get('tab', 'overview').strip().lower()

        if action == 'toggle_status':
            is_active = (family.status or '').lower() == 'active'
            family.status = 'INACTIVE' if is_active else 'ACTIVE'
            family.save(update_fields=['status', 'updated_at'])
            messages.success(request, f"{family.family_name} marked as {family.status}.")

        elif action == 'save_overview':
            family.family_name = request.POST.get('family_name', '').strip() or family.family_name
            family.status = request.POST.get('status', family.status).strip() or 'ACTIVE'
            family.primary_contact = request.POST.get('primary_contact', '').strip()
            family.primary_phone = request.POST.get('primary_phone', '').strip()
            family.secondary_phone = request.POST.get('secondary_phone', '').strip()
            family.primary_email = request.POST.get('primary_email', '').strip()
            family.address = request.POST.get('address', '').strip()
            family.save()
            messages.success(request, f"Updated household details for '{family.family_name}'.")
            active_tab = 'overview'

        elif action == 'save_parent':
            role = request.POST.get('parent_role', 'Mother').strip()
            if role not in ('Mother', 'Father'):
                role = 'Mother'
            self._upsert_parent(family, daycare, request.POST, role)
            messages.success(request, f"Saved {role} details for '{family.family_name}'.")
            active_tab = role.lower()

        elif action == 'add_emergency_contact':
            first_name = request.POST.get('ec_first_name', '').strip()
            last_name = request.POST.get('ec_last_name', '').strip() or 'Contact'
            relationship = request.POST.get('ec_relationship', 'Emergency Contact').strip()
            phone = request.POST.get('ec_phone', '').strip()
            email = request.POST.get('ec_email', '').strip() or None
            if not first_name:
                messages.error(request, "Emergency contact first name is required.")
            else:
                if email and Guardian.objects.filter(email=email).exists():
                    email = None
                g = Guardian.objects.create(
                    daycare=daycare,
                    first_name=first_name,
                    last_name=last_name,
                    phone=phone,
                    email=email,
                    status='Active',
                )
                FamilyGuardian.objects.create(
                    family=family,
                    guardian=g,
                    relationship=relationship,
                    is_primary=False,
                    status='Active',
                )
                messages.success(request, f"Added '{first_name} {last_name}' ({relationship}) to Emergency Contacts.")
            active_tab = 'emergency'

        elif action == 'save_notes':
            family.notes = request.POST.get('notes', '').strip()
            family.save(update_fields=['notes', 'updated_at'])
            messages.success(request, "Family notes saved successfully.")
            active_tab = 'notes'

        elif action == 'rename_family':
            new_name = request.POST.get('family_name', '').strip()
            if not new_name:
                messages.error(request, "Family Name cannot be empty.")
            else:
                old_name = family.family_name
                family.family_name = new_name
                if family.primary_contact == old_name:
                    family.primary_contact = new_name
                family.save(update_fields=['family_name', 'primary_contact', 'updated_at'])
                messages.success(request, f"Family renamed to '{family.family_name}'.")

        elif action == 'delete_family':
            if FamilyChild.objects.filter(family=family, student__deleted_at__isnull=True).exists():
                messages.error(request, "Cannot delete a family that still has active children linked. Remove or reassign children first.")
            else:
                deleted_name = family.family_name
                FamilyGuardian.objects.filter(family=family).delete()
                family.delete()
                messages.success(request, f"Family '{deleted_name}' deleted.")
                return redirect('daycare_families')

        elif action == 'add_child':
            c_first = request.POST.get('first_name', '').strip()
            c_last = request.POST.get('last_name', '').strip() or family.family_name.replace(' Family', '').strip()
            c_gender = request.POST.get('gender', 'male').strip()
            c_dob = request.POST.get('dob', '').strip() or None
            c_program = request.POST.get('program', '').strip()

            if not c_first:
                messages.error(request, "Child's First Name is required.")
                return redirect(f"{reverse('daycare_family_detail', kwargs={'pk': family.id})}?panel=new_child")

            notes_str = self._build_child_notes(c_program, 'Not in school')
            student = Student.objects.create(
                daycare=daycare,
                first_name=c_first,
                last_name=c_last,
                dob=c_dob,
                gender=c_gender,
                joining_date=timezone.now().date(),
                admission_date=timezone.now().date(),
                administrative_notes=notes_str,
                status='Active',
            )
            FamilyChild.objects.get_or_create(family=family, student=student)
            messages.success(request, f"Added '{c_first} {c_last}' to {family.family_name}.")
            return redirect(f"{reverse('daycare_family_detail', kwargs={'pk': family.id})}?tab=child-{student.id}")

        elif action in ('update_child_profile', 'update_child_room', 'update_child_enrolment', 'update_child_medical'):
            student_id = request.POST.get('student_id', '').strip()
            student = get_object_or_404(Student, pk=student_id, daycare=daycare)
            subtab = 'profile'

            if action == 'update_child_profile':
                student.first_name = request.POST.get('first_name', '').strip() or student.first_name
                student.last_name = request.POST.get('last_name', '').strip() or student.last_name
                dob_val = request.POST.get('dob', '').strip()
                student.dob = dob_val if dob_val else None
                student.gender = request.POST.get('gender', student.gender or 'unspecified').strip()
                parsed = self._parse_child_notes(student.administrative_notes)
                school_val = request.POST.get('school_status', parsed['school']).strip()
                school_name_val = request.POST.get('school_name', '').strip()
                student.administrative_notes = self._build_child_notes(
                    parsed['program'], school_val, school_name_val
                )
                student.save()
                messages.success(request, f"Saved profile details for {student.first_name}.")
                subtab = 'profile'

            elif action == 'update_child_room':
                classroom_id = request.POST.get('classroom_id', '').strip() or None
                student.classroom_id = classroom_id
                messages.success(request, f"Updated room assignment for {student.first_name}.")
                subtab = 'room'

            elif action == 'update_child_enrolment':
                parsed = self._parse_child_notes(student.administrative_notes)
                program_val = request.POST.get('program', parsed['program']).strip()
                student.administrative_notes = self._build_child_notes(
                    program_val, parsed['school'], parsed['school_name']
                )
                student.status = request.POST.get('status', student.status).strip() or 'Active'
                joining = request.POST.get('joining_date', '').strip()
                admission = request.POST.get('admission_date', '').strip()
                if joining:
                    student.joining_date = joining
                if admission:
                    student.admission_date = admission
                student.admission_number = request.POST.get('admission_number', '').strip()
                student.save()
                messages.success(request, f"Updated enrolment for {student.first_name}.")
                subtab = 'enrolment'

            elif action == 'update_child_medical':
                student.allergies = request.POST.get('allergies', '').strip()
                student.medical_conditions = request.POST.get('medical_conditions', '').strip()
                student.dietary_restrictions = request.POST.get('dietary_restrictions', '').strip()
                student.doctor_name = request.POST.get('doctor_name', '').strip()
                student.doctor_phone = request.POST.get('doctor_phone', '').strip()
                student.hospital_name = request.POST.get('hospital_name', '').strip()
                student.save()
                messages.success(request, f"Updated medical details for {student.first_name}.")
                subtab = 'medical'

            return redirect(
                f"{reverse('daycare_family_detail', kwargs={'pk': family.id})}?tab=child-{student.id}&subtab={subtab}"
            )

        elif action == 'update_photo':
            student_id = request.POST.get('student_id', '').strip()
            student = get_object_or_404(Student, pk=student_id, daycare=daycare)
            ok, msg = save_profile_photo(request, student)
            if ok:
                messages.success(request, msg)
            else:
                messages.error(request, msg)
            return redirect(
                f"{reverse('daycare_family_detail', kwargs={'pk': family.id})}?tab=child-{student.id}&subtab=profile"
            )

        return redirect(f"{reverse('daycare_family_detail', kwargs={'pk': family.id})}?tab={active_tab}")
