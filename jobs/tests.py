

import json
import re
from datetime import timedelta

from django.core.management import call_command
from django.test import TestCase
from django.urls import reverse
from django.utils import timezone

from jobs.models import Job


class JobSEOTests(TestCase):

    def setUp(self):
        self.job = Job.objects.create(
            title="Python Developer Intern",
            slug="python-developer-intern",
            description="Develop Python applications using Django.",
            location="Hyderabad",
            department="IT",
            job_type="Internship",
            salary="15000",
            closing_date=timezone.localdate() + timedelta(days=30),
            is_active=True,
        )

    def test_job_detail_returns_200(self):
        response = self.client.get(
            reverse('job_detail', kwargs={'slug': self.job.slug})
        )
        self.assertEqual(response.status_code, 200)

    def test_job_detail_contains_json_ld(self):
        response = self.client.get(
            reverse('job_detail', kwargs={'slug': self.job.slug})
        )
        self.assertContains(response, 'application/ld+json')
        self.assertContains(response, 'JobPosting')

    def test_json_ld_is_valid(self):
        response = self.client.get(
            reverse('job_detail', kwargs={'slug': self.job.slug})
        )
        html = response.content.decode()

        match = re.search(
            r'<script type="application/ld\+json">(.*?)</script>',
            html,
            re.DOTALL
        )

        self.assertIsNotNone(match)
        data = json.loads(match.group(1))

        self.assertEqual(data['@type'], 'JobPosting')
        self.assertEqual(data['title'], self.job.title)
        self.assertEqual(
            data['hiringOrganization']['name'],
            'Avalanche High-Tech Enterprises'
        )

    def test_expired_job_returns_404(self):
        self.job.closing_date = timezone.localdate() - timedelta(days=1)
        self.job.save()

        response = self.client.get(
            reverse('job_detail', kwargs={'slug': self.job.slug})
        )
        self.assertEqual(response.status_code, 404)

    def test_sitemap_contains_active_job(self):
        response = self.client.get('/sitemap.xml')
        self.assertEqual(response.status_code, 200)
        self.assertContains(response, self.job.slug)

    def test_sitemap_excludes_expired_job(self):
        self.job.closing_date = timezone.localdate() - timedelta(days=1)
        self.job.save()

        response = self.client.get('/sitemap.xml')
        self.assertNotContains(response, self.job.slug)

    def test_expire_jobs_command(self):
        expired_job = Job.objects.create(
            title="Expired Developer",
            slug="expired-developer",
            description="Expired job description",
            location="Hyderabad",
            department="IT",
            job_type="Full-time",
            salary="20000",
            closing_date=timezone.localdate() - timedelta(days=1),
            is_active=True,
        )

        call_command('expire_jobs')

        expired_job.refresh_from_db()
        self.assertFalse(expired_job.is_active)

        self.job.refresh_from_db()
        self.assertTrue(self.job.is_active)


from unittest.mock import patch
from django.contrib.auth import get_user_model
from django.test import override_settings
from jobs.models import Payment, WebhookEvent, JobCreditBalance


@override_settings(RAZORPAY_WEBHOOK_SECRET='test_webhook_secret')
class PaymentWebhookTests(TestCase):

    def setUp(self):
        self.user = get_user_model().objects.create_user(
            username='paymenttester',
            email='paymenttester@example.com',
            password='test-password-123'
        )

        self.payment = Payment.objects.create(
            user=self.user,
            plan_id='basic',
            plan_name='Basic',
            job_credits=1,
            razorpay_order_id='order_test_123',
            amount=58882,
            currency='INR',
            status='created'
        )

        self.url = reverse('razorpay_webhook')


    def send_webhook(self, event_type, event_id, status, amount=None, **extra):
        payment_entity = {
            'id': 'pay_test_123',
            'order_id': self.payment.razorpay_order_id,
            'amount': amount if amount is not None else self.payment.amount,
            'currency': self.payment.currency,
            'status': status,
            'method': 'card',
        }
        payment_entity.update(extra)

        payload = {
            'event': event_type,
            'payload': {
                'payment': {
                    'entity': payment_entity
                }
            }
        }

        if event_type == 'order.paid':
            payload['payload']['order'] = {
                'entity': {
                    'id': self.payment.razorpay_order_id,
                    'status': 'paid'
                }
            }

        with patch(
            'jobs.views.razorpay.Client'
        ) as mock_client:
            mock_client.return_value.utility.verify_webhook_signature.return_value = None

            response = self.client.post(
                self.url,
                data=json.dumps(payload),
                content_type='application/json',
                HTTP_X_RAZORPAY_SIGNATURE='test_signature',
                HTTP_X_RAZORPAY_EVENT_ID=event_id
            )

        return response


    def test_failed_payment_is_recorded_without_credits(self):
        response = self.send_webhook(
            'payment.failed',
            'event_failed_1',
            'failed',
            error_description='Payment declined'
        )

        self.assertEqual(response.status_code, 200)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'failed')
        self.assertFalse(self.payment.credits_awarded)
        self.assertFalse(
            JobCreditBalance.objects.filter(user=self.user).exists()
        )

    def test_refunded_payment_is_recorded(self):
        self.payment.status = 'captured'
        self.payment.razorpay_payment_id = 'pay_test_123'
        self.payment.credits_awarded = True
        self.payment.save()

        response = self.send_webhook(
            'payment.refunded',
            'event_refunded_1',
            'refunded'
        )

        self.assertEqual(response.status_code, 200)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'refunded')

    def test_late_captured_event_does_not_reverse_refund(self):
        self.payment.status = 'refunded'
        self.payment.razorpay_payment_id = 'pay_test_123'
        self.payment.credits_awarded = True
        self.payment.save()

        response = self.send_webhook(
            'payment.captured',
            'event_late_capture_1',
            'captured'
        )

        self.assertEqual(response.status_code, 200)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'refunded')

    def test_duplicate_webhook_event_is_ignored(self):
        first_response = self.send_webhook(
            'payment.failed',
            'event_duplicate_1',
            'failed'
        )

        second_response = self.send_webhook(
            'payment.failed',
            'event_duplicate_1',
            'failed'
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)

        self.assertEqual(
            WebhookEvent.objects.filter(
                event_id='event_duplicate_1'
            ).count(),
            1
        )

    def test_authorized_payment_does_not_award_credits(self):
        self.payment.status = 'authorized'
        self.payment.save()

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'authorized')
        self.assertFalse(self.payment.credits_awarded)
        self.assertFalse(
            JobCreditBalance.objects.filter(user=self.user).exists()
        )

    @patch('jobs.views.razorpay.Client')
    def test_pending_payment_is_not_confirmed(self, mock_client):
        self.client.force_login(self.user)

        mock_client.return_value.utility.verify_payment_signature.return_value = None
        mock_client.return_value.payment.fetch.return_value = {
            'id': 'pay_test_123',
            'order_id': self.payment.razorpay_order_id,
            'amount': self.payment.amount,
            'currency': 'INR',
            'status': 'pending',
            'method': 'card',
        }

        response = self.client.post(
            reverse('verify_razorpay_payment'),
            {
                'razorpay_order_id': self.payment.razorpay_order_id,
                'razorpay_payment_id': 'pay_test_123',
                'razorpay_signature': 'test_signature',
            }
        )

        self.assertEqual(response.status_code, 409)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'created')
        self.assertFalse(self.payment.credits_awarded)
        self.assertFalse(
            JobCreditBalance.objects.filter(user=self.user).exists()
        )

    @patch('jobs.views.razorpay.Client')
    def test_failed_checkout_payment_is_recorded(self, mock_client):
        self.client.force_login(self.user)

        mock_client.return_value.utility.verify_payment_signature.return_value = None
        mock_client.return_value.payment.fetch.return_value = {
            'id': 'pay_test_123',
            'order_id': self.payment.razorpay_order_id,
            'amount': self.payment.amount,
            'currency': 'INR',
            'status': 'failed',
            'method': 'card',
            'error_description': 'Payment declined',
        }

        response = self.client.post(
            reverse('verify_razorpay_payment'),
            {
                'razorpay_order_id': self.payment.razorpay_order_id,
                'razorpay_payment_id': 'pay_test_123',
                'razorpay_signature': 'test_signature',
            }
        )

        self.assertEqual(response.status_code, 409)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'failed')
        self.assertEqual(self.payment.failure_reason, 'Payment declined')
        self.assertFalse(self.payment.credits_awarded)
        self.assertFalse(
            JobCreditBalance.objects.filter(user=self.user).exists()
        )

    def test_tampered_payment_amount_is_rejected(self):
        response = self.send_webhook(
            'payment.captured',
            'event_tampered_amount_1',
            'captured',
            amount=self.payment.amount + 100
        )

        self.assertEqual(response.status_code, 400)

        self.payment.refresh_from_db()
        self.assertEqual(self.payment.status, 'created')
        self.assertFalse(self.payment.credits_awarded)

        self.assertFalse(
            JobCreditBalance.objects.filter(user=self.user).exists()
        )


    @patch('jobs.views.schedule_payment_documents')
    def test_successful_payment_awards_credits_only_once(self, mock_documents):
        first_response = self.send_webhook(
            'payment.captured',
            'event_success_1',
            'captured'
        )

        second_response = self.send_webhook(
            'payment.captured',
            'event_success_1',
            'captured'
        )

        self.assertEqual(first_response.status_code, 200)
        self.assertEqual(second_response.status_code, 200)

        self.payment.refresh_from_db()

        self.assertEqual(self.payment.status, 'captured')
        self.assertTrue(self.payment.credits_awarded)

        balance = JobCreditBalance.objects.get(user=self.user)
        self.assertEqual(balance.available_credits, 1)

        mock_documents.assert_called_once()
