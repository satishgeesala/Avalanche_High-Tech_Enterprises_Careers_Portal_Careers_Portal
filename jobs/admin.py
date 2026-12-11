import logging

from django.contrib import admin, messages
from django.utils.html import format_html
from django.urls import reverse

from .models import Job, Application, Payment

logger = logging.getLogger(__name__)

@admin.register(Job)
class JobAdmin(admin.ModelAdmin):
    list_display = (
        'title',
        'location',
        'department',
        'job_type',
        'closing_date',
        'is_active',
    )
    list_filter = ('is_active', 'job_type', 'department')
    search_fields = ('title', 'location', 'department')



@admin.register(Application)
class ApplicationAdmin(admin.ModelAdmin):
    list_display = (
        'full_name',
        'email',
        'job',
        'applied_at',
        'view_resume',
    )

    search_fields = ('full_name', 'email')
    list_filter = ('applied_at',)

    readonly_fields = ('resume_preview',)

    fields = (
        'job',
        'full_name',
        'email',
        'phone',
        'resume',
        'resume_preview',
        'cover_letter',
    )

    @admin.display(description='Resume Preview')
    def resume_preview(self, obj):
        if obj and obj.resume:
            url = reverse(
                'download_resume',
                args=[obj.id]
            )

            return format_html(
                '<iframe src="{}" width="100%" height="700" '
                'style="border:1px solid #ccc; border-radius:8px;" '
                'title="Applicant Resume"></iframe>',
                url
            )

        return "No resume uploaded"

    @admin.display(description='Resume')
    def view_resume(self, obj):
        if obj and obj.resume:
            url = reverse(
                'download_resume',
                args=[obj.id]
            )
            return format_html(
                '<a href="{}" target="_blank">View Resume</a>',
                url
            )

        return "No resume"

@admin.register(Payment)
class PaymentAdmin(admin.ModelAdmin):
    list_display = (
        'id',
        'user',
        'plan_name',
        'amount',
        'currency',
        'status',
        'documents_email_sent',
        'created_at',
    )

    list_filter = (
        'status',
        'documents_email_sent',
        'created_at',
    )

    search_fields = (
        'user__email',
        'razorpay_order_id',
        'razorpay_payment_id',
    )

    def has_add_permission(self, request):
        return False

    def has_delete_permission(self, request, obj=None):
        return False

    readonly_fields = (
        'user',
        'plan_id',
        'plan_name',
        'job_credits',
        'razorpay_order_id',
        'razorpay_payment_id',
        'amount',
        'currency',
        'status',
        'invoice_file',
        'receipt_file',
        'documents_email_sent',
        'documents_email_processing',
        'documents_email_started_at',
        'created_at',
        'updated_at',
        'credits_awarded',
        'failure_reason',
        'payment_details',
    )

    actions = ['retry_payment_documents_email']

    @admin.action(description="Retry invoice and receipt email")
    def retry_payment_documents_email(self, request, queryset):
        from .payment_emails import send_payment_documents

        success_count = 0
        skipped_count = 0

        for payment in queryset:
            if payment.status != "captured":
                skipped_count += 1
                continue

            if payment.documents_email_sent:
                skipped_count += 1
                continue

            try:
                if send_payment_documents(payment.pk):
                    success_count += 1
                else:
                    skipped_count += 1
            except Exception:
                logger.exception(
                    "Admin retry failed for payment %s",
                    payment.pk,
                )
                skipped_count += 1

        if success_count:
            self.message_user(
                request,
                f"Document email sent for {success_count} payment(s).",
                messages.SUCCESS,
            )

        if skipped_count:
            self.message_user(
                request,
                f"{skipped_count} payment(s) skipped or failed. Check Render logs.",
                messages.WARNING,
            )
