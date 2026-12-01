from __future__ import annotations

import logging

from rest_framework import generics, status
from rest_framework.exceptions import ValidationError
from rest_framework.permissions import AllowAny, IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from admin_backend.api.auth import (
    KIND_CLIENT,
    KIND_USER,
    hash_token,
    issue_jwt,
    verify_password,
)
from admin_backend.api.drive import upload_public_image
from admin_backend.api.filters import apply_notification_filters
from admin_backend.api.local_photos import delete_photo, list_photos, save_photo
from admin_backend.api.models import AdminClient, AdminUser, Notification
from admin_backend.api.phone_file import parse_phone_file
from admin_backend.api.serializers import (
    AuthTokenSerializer,
    ManualSendSerializer,
    NotificationSerializer,
)
from admin_backend.api.services import enqueue_bulk_campaign, send_manual_message
from app.phone import PhoneError, normalize_phone

logger = logging.getLogger(__name__)


class AuthTokenView(APIView):
    authentication_classes = []
    permission_classes = [AllowAny]

    def post(self, request):
        serializer = AuthTokenSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data

        if data["mode"] == "user":
            user = AdminUser.objects.filter(username=data["username"], is_active=True).first()
            if user is None or not verify_password(data["password"], user.password_hash):
                return Response({"detail": "invalid credentials"}, status=status.HTTP_401_UNAUTHORIZED)
            token = issue_jwt(subject_id=user.id, name=user.username, kind=KIND_USER)
            return Response({"access_token": token, "token_type": "Bearer", "kind": KIND_USER})

        token_hash = hash_token(data["token"])
        client = AdminClient.objects.filter(
            name=data["name"],
            token_hash=token_hash,
            is_active=True,
        ).first()
        if client is None:
            return Response({"detail": "invalid credentials"}, status=status.HTTP_401_UNAUTHORIZED)

        token = issue_jwt(subject_id=client.id, name=client.name, kind=KIND_CLIENT)
        return Response({"access_token": token, "token_type": "Bearer", "kind": KIND_CLIENT})


class NotificationListView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer

    def paginate_queryset(self, queryset):
        # Full campaign dump for history expand.
        if (self.request.query_params.get("campaign_id") or "").strip():
            return None
        return super().paginate_queryset(queryset)

    def get_queryset(self):
        return apply_notification_filters(
            Notification.objects.all().order_by("-created_at"),
            self.request.query_params,
        )


class NotificationByPhoneView(generics.ListAPIView):
    permission_classes = [IsAuthenticated]
    serializer_class = NotificationSerializer

    def get_queryset(self):
        try:
            phone = normalize_phone(self.kwargs["phone"])
        except PhoneError as exc:
            raise ValidationError({"phone": str(exc)}) from exc
        return apply_notification_filters(
            Notification.objects.all().order_by("-created_at"),
            self.request.query_params,
            force_phone=phone,
        )


class ManualSendView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        serializer = ManualSendSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)

        try:
            notif = send_manual_message(
                phone_raw=serializer.validated_data["phone"],
                text=serializer.validated_data["text"],
                image_url=serializer.validated_data.get("image_url") or None,
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except RuntimeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        return Response(
            NotificationSerializer(notif).data,
            status=status.HTTP_202_ACCEPTED if notif.status == "pending" else status.HTTP_200_OK,
        )


class MediaUploadView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "file is required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            result = upload_public_image(
                filename=upload.name or "upload.jpg",
                data=upload.read(),
                content_type=getattr(upload, "content_type", None),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except RuntimeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)
        except Exception:
            logger.exception("drive_upload_failed")
            return Response({"detail": "drive upload failed"}, status=status.HTTP_502_BAD_GATEWAY)
        return Response(result, status=status.HTTP_201_CREATED)


class ParsePhonesView(APIView):
    """Validate/import preview: count phones without sending."""

    permission_classes = [IsAuthenticated]

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "file is required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            phones, invalid = parse_phone_file(
                filename=upload.name or "",
                data=upload.read(),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        return Response({
            "total": len(phones),
            "invalid_count": len(invalid),
            "invalid": invalid[:20],
        })


class BulkSendView(APIView):
    permission_classes = [IsAuthenticated]

    def post(self, request):
        text = (request.data.get("text") or "").strip()
        image_url = (request.data.get("image_url") or "").strip()
        if not text and not image_url:
            return Response({"detail": "text or image_url is required"}, status=status.HTTP_400_BAD_REQUEST)
        if len(text) > 4000:
            return Response({"detail": "text too long"}, status=status.HTTP_400_BAD_REQUEST)

        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "file is required"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            phones, invalid = parse_phone_file(
                filename=upload.name or "",
                data=upload.read(),
            )
            result = enqueue_bulk_campaign(phones=phones, text=text, image_url=image_url or None)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except RuntimeError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_503_SERVICE_UNAVAILABLE)

        result["invalid"] = invalid[:50]
        result["invalid_count"] = len(invalid)
        return Response(result, status=status.HTTP_202_ACCEPTED)


def _photo_payload(item) -> dict:
    return {
        "name": item.name,
        "url": item.url,
        "size": item.size,
        "mtime": item.mtime,
    }


class LocalPhotoListUploadView(APIView):
    """Local /photos file store for photos-admin UI."""

    permission_classes = [IsAuthenticated]

    def get(self, request):
        try:
            page = int(request.query_params.get("page") or 1)
        except ValueError:
            page = 1
        try:
            page_size = int(request.query_params.get("page_size") or 50)
        except ValueError:
            page_size = 50
        items, total = list_photos(page=page, page_size=page_size)
        return Response({
            "count": total,
            "page": max(1, page),
            "page_size": min(100, max(1, page_size)),
            "results": [_photo_payload(i) for i in items],
        })

    def post(self, request):
        upload = request.FILES.get("file")
        if upload is None:
            return Response({"detail": "file is required"}, status=status.HTTP_400_BAD_REQUEST)
        try:
            item, created = save_photo(
                filename=upload.name or "upload.jpg",
                data=upload.read(),
            )
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except OSError as exc:
            return Response(
                {"detail": f"cannot write photo: {exc.strerror or exc}"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        body = {**_photo_payload(item), "created": created, "existed": not created}
        return Response(
            body,
            status=status.HTTP_201_CREATED if created else status.HTTP_200_OK,
        )


class LocalPhotoDetailView(APIView):
    permission_classes = [IsAuthenticated]

    def delete(self, request, name: str):
        try:
            delete_photo(name)
        except ValueError as exc:
            return Response({"detail": str(exc)}, status=status.HTTP_400_BAD_REQUEST)
        except FileNotFoundError:
            return Response({"detail": "not found"}, status=status.HTTP_404_NOT_FOUND)
        except OSError as exc:
            return Response(
                {"detail": f"cannot delete photo: {exc.strerror or exc}"},
                status=status.HTTP_503_SERVICE_UNAVAILABLE,
            )
        return Response(status=status.HTTP_204_NO_CONTENT)
