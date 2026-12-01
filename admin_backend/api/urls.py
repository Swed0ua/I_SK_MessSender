from __future__ import annotations

from django.urls import path

from admin_backend.api.views import (
    AuthTokenView,
    BulkSendView,
    LocalPhotoDetailView,
    LocalPhotoListUploadView,
    ManualSendView,
    MediaUploadView,
    NotificationByPhoneView,
    NotificationListView,
    ParsePhonesView,
)

urlpatterns = [
    path("auth/token", AuthTokenView.as_view(), name="auth-token"),
    path("media/upload", MediaUploadView.as_view(), name="media-upload"),
    path("photos", LocalPhotoListUploadView.as_view(), name="local-photos"),
    path("photos/<str:name>", LocalPhotoDetailView.as_view(), name="local-photo-detail"),
    path("notifications", NotificationListView.as_view(), name="notifications-list"),
    path(
        "notifications/by-phone/<str:phone>",
        NotificationByPhoneView.as_view(),
        name="notifications-by-phone",
    ),
    path("notifications/send", ManualSendView.as_view(), name="notifications-send"),
    path("notifications/parse-phones", ParsePhonesView.as_view(), name="notifications-parse-phones"),
    path("notifications/send-bulk", BulkSendView.as_view(), name="notifications-send-bulk"),
]
