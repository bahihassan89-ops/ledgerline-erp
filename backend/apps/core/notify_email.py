"""Email delivery for in-app notifications. Best-effort only, mirrors push.py: a failed send is
logged and swallowed by notify._email() -- the in-app Notification already exists regardless of
whether the email goes out. Per-user opt-out: User.notify_email_enabled (default True)."""
import logging

from django.conf import settings
from django.core.mail import send_mail

logger = logging.getLogger(__name__)


def send_notification_email(notif):
    user = notif.user
    if not user.notify_email_enabled or not user.email:
        return
    link = f"{settings.CORS_ALLOWED_ORIGINS[0]}{notif.url}" if notif.url and settings.CORS_ALLOWED_ORIGINS else notif.url
    body = notif.body or notif.title
    if link:
        body = f"{body}\n\n{link}"
    send_mail(subject=notif.title, message=body, from_email=settings.DEFAULT_FROM_EMAIL,
              recipient_list=[user.email], fail_silently=False)
