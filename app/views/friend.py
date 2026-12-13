# D:\project\Python\MyLibrary\app\views\friend.py
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models import FriendRequest, Friendship, Notification, User
from app.serializers.friend import (
    FriendRequestCreateSerializer,
    FriendRequestRejectSerializer,
    FriendRequestOutSerializer,
    FriendRequestListOutSerializer,
    FriendOutSerializer,
    FriendListOutSerializer,
)
from app.utils import friend_ids, parse_page, push_notification

# 从模型 STATUS_CHOICES 派生合法状态集，模型加状态时自动同步（与借阅申请同模式）
_VALID_STATUSES = {choice[0] for choice in FriendRequest.STATUS_CHOICES}

def _apply_status_filter(request, queryset):
    status_filter = request.query_params.get("status")
    if not status_filter:
        return queryset, None
    if status_filter not in _VALID_STATUSES:
        return None, Response(
            {"detail": "status 参数只支持 " + " / ".join(sorted(_VALID_STATUSES))},
            status=status.HTTP_400_BAD_REQUEST,
        )
    return queryset.filter(status=status_filter), None

class FriendRequestCreateView(APIView):
    """发起好友请求"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="发起好友请求",
        description="不能加自己、已是好友、已有pending请求均返回400；被申请人不存在返回404",
        request=FriendRequestCreateSerializer, responses=FriendRequestOutSerializer,
    )
    def post(self, request):
        # 字段级校验最先：addressee_id 必填且为整数
        serializer = FriendRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        addressee_id = data["addressee_id"]

        addressee = get_object_or_404(User, user_id=addressee_id)
        if addressee_id == request.user.pk:
            return Response({"detail": "不能添加自己为好友"}, status=status.HTTP_400_BAD_REQUEST)

        # 已是好友：用 sorted 找无向关系
        a, b = sorted([request.user.pk, addressee_id])
        if Friendship.objects.filter(user_a_id=a, user_b_id=b).exists():
            return Response({"detail": "你们已经是好友"}, status=status.HTTP_400_BAD_REQUEST)

        if FriendRequest.objects.filter(
            requester=request.user, addressee=addressee, status=FriendRequest.STATUS_PENDING
        ).exists():
            return Response({"detail": "你已发送过好友请求，请等待处理"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                friend_request = serializer.save(requester=request.user, addressee=addressee)
                # v0.4.1：通知被申请人，与申请同事务（申请回滚则通知不产生）
                push_notification(
                    recipient=addressee,
                    notification_type=Notification.TYPE_FRIEND_REQUEST_RECEIVED,
                    content=f"{request.user.username} 请求添加你为好友：{friend_request.message}",
                    target_type="friend_request",
                    target_id=friend_request.request_id,
                )
        except IntegrityError:
            # 部分唯一约束兜底并发
            return Response({"detail": "你已发送过好友请求，请等待处理"}, status=status.HTTP_400_BAD_REQUEST)
        return Response(FriendRequestOutSerializer(friend_request).data, status=status.HTTP_201_CREATED)

class _BaseFriendRequestListView(APIView):
    """sent / received 公共骨架：分页 + 状态过滤 + 统一序列化"""

    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        raise NotImplementedError

    @extend_schema(
        summary="好友请求列表",
        parameters=[
            OpenApiParameter(name="status", description="pending/accepted/rejected/cancelled，不传返回全部", required=False, type=str),
            OpenApiParameter(name="page", description="页码，默认1", required=False, type=int),
            OpenApiParameter(name="page_size", description="每页数量，默认10，最大50", required=False, type=int),
        ],
        responses=FriendRequestListOutSerializer,
    )
    def get(self, request):
        page, page_size = parse_page(request)
        if page is None:
            return Response({"detail": "page 和 page_size 参数必须是正整数"}, status=status.HTTP_400_BAD_REQUEST)
        queryset = self.get_queryset(request).select_related("requester", "addressee")
        queryset, error = _apply_status_filter(request, queryset)
        if error:
            return error
        result = {
            "total": queryset.count(),
            "page": page,
            "page_size": page_size,
            "items": queryset[(page - 1) * page_size:page * page_size],
        }
        return Response(FriendRequestListOutSerializer(result).data, status=status.HTTP_200_OK)

class FriendRequestSentListView(_BaseFriendRequestListView):
    """我发出的好友请求"""

    def get_queryset(self, request):
        return FriendRequest.objects.filter(requester=request.user)

class FriendRequestReceivedListView(_BaseFriendRequestListView):
    """我收到的好友请求：addressee=me 归属校验（IDOR 防护）"""

    def get_queryset(self, request):
        return FriendRequest.objects.filter(addressee=request.user)

class FriendRequestAcceptView(APIView):
    """接受好友请求：CAS 抢占处理权 + 事务内建 Friendship"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="接受好友请求", request=None, responses=FriendRequestOutSerializer)
    def post(self, request, request_id: int):
        # addressee=me 归属条件：不是发给我的 → 404
        friend_request = get_object_or_404(
            FriendRequest, request_id=request_id, addressee=request.user,
        )
        try:
            with transaction.atomic():
                # CAS：判断仍是 pending 与更新合成一条 SQL
                updated = FriendRequest.objects.filter(
                    pk=friend_request.pk, addressee=request.user, status=FriendRequest.STATUS_PENDING
                ).update(
                    status=FriendRequest.STATUS_ACCEPTED,
                    decided_at=timezone.now(),
                    updated_at=timezone.now(),
                )
                if updated == 0:
                    return Response({"detail": "该请求已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)
                # 无向关系去重：永远 sorted，小的放 user_a；get_or_create 幂等
                a, b = sorted([friend_request.requester_id, friend_request.addressee_id])
                Friendship.objects.get_or_create(user_a_id=a, user_b_id=b)
                # v0.4.1：通知发起人，与好友关系事实同事务
                push_notification(
                    recipient=friend_request.requester_id,
                    notification_type=Notification.TYPE_FRIEND_REQUEST_ACCEPTED,
                    content=f"{request.user.username} 已接受你的好友申请",
                    target_type="friend_request",
                    target_id=friend_request.request_id,
                )
        except IntegrityError:
            return Response({"detail": "该请求已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)
        friend_request.refresh_from_db()
        return Response(FriendRequestOutSerializer(friend_request).data, status=status.HTTP_200_OK)

class FriendRequestRejectView(APIView):
    """拒绝好友请求：CAS 抢占处理权，记录拒绝原因"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="拒绝好友请求", request=FriendRequestRejectSerializer, responses=FriendRequestOutSerializer)
    def post(self, request, request_id: int):
        friend_request = get_object_or_404(
            FriendRequest, request_id=request_id, addressee=request.user,
        )
        serializer = FriendRequestRejectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reject_reason = serializer.validated_data.get("reject_reason") or ""

        updated = FriendRequest.objects.filter(
            pk=friend_request.pk, addressee=request.user, status=FriendRequest.STATUS_PENDING
        ).update(
            status=FriendRequest.STATUS_REJECTED,
            decided_at=timezone.now(),
            reject_reason=reject_reason,
            updated_at=timezone.now(),
        )
        if updated == 0:
            return Response({"detail": "该请求已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)
        # v0.4.1：通知发起人，CAS 成功后才通知
        push_notification(
            recipient=friend_request.requester_id,
            notification_type=Notification.TYPE_FRIEND_REQUEST_REJECTED,
            content=f"{request.user.username} 拒绝了你的好友申请：{reject_reason or '未填写原因'}",
            target_type="friend_request",
            target_id=friend_request.request_id,
        )
        friend_request.refresh_from_db()
        return Response(FriendRequestOutSerializer(friend_request).data, status=status.HTTP_200_OK)

class FriendRequestCancelView(APIView):
    """撤回好友请求：仅发起人，CAS"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="撤回好友请求", request=None, responses=FriendRequestOutSerializer)
    def post(self, request, request_id: int):
        # requester=me 归属条件：不是我发的 → 404
        friend_request = get_object_or_404(
            FriendRequest, request_id=request_id, requester=request.user,
        )
        updated = FriendRequest.objects.filter(
            pk=friend_request.pk, requester=request.user, status=FriendRequest.STATUS_PENDING
        ).update(
            status=FriendRequest.STATUS_CANCELLED,
            decided_at=timezone.now(),
            updated_at=timezone.now(),
        )
        if updated == 0:
            return Response({"detail": "该请求已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)
        friend_request.refresh_from_db()
        return Response(FriendRequestOutSerializer(friend_request).data, status=status.HTTP_200_OK)

class FriendListView(APIView):
    """我的好友列表（分页 + keyword 搜索）"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="我的好友列表",
        parameters=[
            OpenApiParameter(name="keyword", description="按用户名模糊搜索", required=False, type=str),
            OpenApiParameter(name="page", description="页码，默认1", required=False, type=int),
            OpenApiParameter(name="page_size", description="每页数量，默认10，最大50", required=False, type=int),
        ],
        responses=FriendListOutSerializer,
    )
    def get(self, request):
        page, page_size = parse_page(request)
        if page is None:
            return Response({"detail": "page 和 page_size 参数必须是正整数"}, status=status.HTTP_400_BAD_REQUEST)

        fids = friend_ids(request.user)
        queryset = User.objects.filter(pk__in=fids).order_by("user_id")
        keyword = request.query_params.get("keyword", "").strip()
        if keyword:
            queryset = queryset.filter(username__icontains=keyword)

        result = {
            "total": queryset.count(),
            "page": page,
            "page_size": page_size,
            "items": queryset[(page - 1) * page_size:page * page_size],
        }
        return Response(FriendListOutSerializer(result).data, status=status.HTTP_200_OK)

class FriendDeleteView(APIView):
    """删除好友：找到包含双方的无向关系删除；非好友返回 404"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="删除好友", responses=None)
    def delete(self, request, user_id: int):
        # 用 sorted 找唯一关系；关系不存在 → 404（不泄露该用户是否存在，沿用 IDOR 原则）
        a, b = sorted([request.user.pk, user_id])
        friendship = get_object_or_404(Friendship, user_a_id=a, user_b_id=b)
        friendship.delete()
        return Response(status=status.HTTP_204_NO_CONTENT)