# D:\project\Python\MyLibrary\app\views\borrow_request.py
from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models import Book, BorrowRecord, BorrowRequest, Notification
from app.serializers.borrow_request import (
    BorrowRequestCreateSerializer,
    BorrowRequestRejectSerializer,
    BorrowRequestOutSerializer,
    BorrowRequestListOutSerializer,
)
from app.utils import get_visible_book, parse_page, push_notification

# 从模型 STATUS_CHOICES 派生合法状态集，杜绝与模型定义重复硬编码（模型加状态时这里自动同步）
_VALID_STATUSES = {choice[0] for choice in BorrowRequest.STATUS_CHOICES}

def _apply_status_filter(request, queryset):
    status_filter = request.query_params.get("status")
    if not status_filter:
        return queryset, None
    if status_filter not in _VALID_STATUSES:
        return None, Response({"detail": "status 参数只支持 " + " / ".join(sorted(_VALID_STATUSES))},
                              status=status.HTTP_400_BAD_REQUEST)
    return queryset.filter(status=status_filter), None

class BorrowRequestCreateView(APIView):
    """发起借阅申请（借他人的书）"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="发起借阅申请",
        description="书须对申请者可见（自己/public/好友的friends_only）；自己的书、在借的书、已有pending申请均返回400",
        request=BorrowRequestCreateSerializer, responses=BorrowRequestOutSerializer,
    )
    def post(self, request):
        # 先做字段级校验（格式错误最先反馈），book_id 的必填/整数校验由序列化器统一负责
        serializer = BorrowRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        data = serializer.validated_data
        book_id = data["book_id"]

        # 校验顺序即契约语义：先可见性（404 不泄露存在性），后业务规则（400 说明原因）
        # 三档可见性：自己 / public / 好友的 friends_only（与 GET /book/<id> 共用同一函数）
        book = get_visible_book(request.user, book_id)
        if book.owner_id == request.user.pk:
            return Response({"detail": "不能申请借阅自己的图书"}, status=status.HTTP_400_BAD_REQUEST)
        # v0.4.0：在借判定改由未归还记录派生，不再读 book.borrow_status 字段
        if BorrowRecord.objects.filter(book=book, return_date__isnull=True).exists():
            return Response({"detail": "该书当前已借出，暂不接受申请"}, status=status.HTTP_400_BAD_REQUEST)
        if BorrowRequest.objects.filter(book=book, requester=request.user,
                                        status=BorrowRequest.STATUS_PENDING).exists():
            return Response({"detail": "你已有一条待处理的申请，请等待处理"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                borrow_request = serializer.save(book=book, requester=request.user)
                # v0.4.1：通知书主，与申请同事务（申请回滚则通知不产生）
                push_notification(
                    recipient=book.owner_id,
                    notification_type=Notification.TYPE_BORROW_REQUEST_RECEIVED,
                    content=f"{request.user.username} 申请借阅《{book.book_name}》：{borrow_request.message}",
                    target_type="borrow_request",
                    target_id=borrow_request.request_id,
                )
        except IntegrityError:
            # 部分唯一约束兜底并发：两个请求同时通过查重，只有一个能插入成功
            return Response({"detail": "你已有一条待处理的申请，请等待处理"}, status=status.HTTP_400_BAD_REQUEST)
        return Response(BorrowRequestOutSerializer(borrow_request).data, status=status.HTTP_201_CREATED)

class _BaseBorrowRequestListView(APIView):
    """sent / received 两个列表的公共骨架：分页 + 状态过滤 + 统一序列化"""

    permission_classes = [IsAuthenticated]

    def get_queryset(self, request):
        raise NotImplementedError

    @extend_schema(
        summary="借阅申请列表",
        parameters=[
            OpenApiParameter(name="status", description="pending/approved/rejected/cancelled，不传返回全部", required=False, type=str),
            OpenApiParameter(name="page", description="页码，默认1", required=False, type=int),
            OpenApiParameter(name="page_size", description="每页数量，默认10，最大50", required=False, type=int),
        ],
        responses=BorrowRequestListOutSerializer,
    )
    def get(self, request):
        page, page_size = parse_page(request)
        if page is None:
            return Response({"detail": "page 和 page_size 参数必须是正整数"}, status=status.HTTP_400_BAD_REQUEST)
        # select_related 预加载 book/requester：序列化 book_name、requester_name 不触发 N+1
        queryset = self.get_queryset(request).select_related("book", "requester")
        queryset, error = _apply_status_filter(request, queryset)
        if error:
            return error
        result = {
            "total": queryset.count(),
            "page": page,
            "page_size": page_size,
            "items": queryset[(page - 1) * page_size:page * page_size],
        }
        return Response(BorrowRequestListOutSerializer(result).data, status=status.HTTP_200_OK)

class BorrowRequestSentListView(_BaseBorrowRequestListView):
    """我发出的申请"""

    def get_queryset(self, request):
        return BorrowRequest.objects.filter(requester=request.user)

class BorrowRequestReceivedListView(_BaseBorrowRequestListView):
    """我收到的申请：book__owner 跨表归属校验（IDOR 防护）"""

    def get_queryset(self, request):
        return BorrowRequest.objects.filter(book__owner=request.user)

class BorrowRequestApproveView(APIView):
    """批准申请：CAS 抢占处理权 + 行锁书派生复查 + 事务内生成借阅记录 + 自动拒绝其余pending"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="批准借阅申请", request=None, responses=BorrowRequestOutSerializer)
    def post(self, request, request_id: int):
        # book__owner 跨表条件：申请不存在 / 书不是我的 -> 统一 404（IDOR 防护）
        borrow_request = get_object_or_404(
            BorrowRequest.objects.select_related("book", "requester"),
            request_id=request_id,
            book__owner=request.user,
        )
        # 防御纵深：正常流程在申请时已拦，但防止 Admin/修数据脚本插入脏数据后书主批准自己的申请
        if borrow_request.requester_id == request.user.pk:
            return Response({"detail": "不能批准自己的借阅申请"}, status=status.HTTP_400_BAD_REQUEST)
        if borrow_request.status != BorrowRequest.STATUS_PENDING:
            return Response({"detail": "该申请已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)
        book = borrow_request.book
        # 快速失败：派生校验（存在未归还记录即已借出），减少无意义加锁
        if BorrowRecord.objects.filter(book=book, return_date__isnull=True).exists():
            return Response({"detail": "该书已被借出，无法批准"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                # 行锁书，事务内权威复查（与借出共用同一防线），锁顺序固定先书后记录避免死锁
                book = Book.objects.select_for_update().get(pk=book.pk)
                if BorrowRecord.objects.filter(book=book, return_date__isnull=True).exists():
                    return Response({"detail": "该书已被借出，无法批准"}, status=status.HTTP_400_BAD_REQUEST)

                # CAS（Compare-And-Swap）：把"状态仍是 pending"的判断与更新合成一条 SQL，
                # 由数据库仲裁并发——不依赖唯一约束的隐式兜底，即使约束被误删也不会刷出重复记录
                updated = BorrowRequest.objects.filter(
                    pk=borrow_request.pk, status=BorrowRequest.STATUS_PENDING
                ).update(
                    status=BorrowRequest.STATUS_APPROVED,
                    decided_at=timezone.now(),
                    decided_by=request.user,
                    updated_at=timezone.now(),
                )
                if updated == 0:
                    # 并发下已被其他请求处理
                    return Response({"detail": "该申请已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)

                # borrower_name 取申请人用户名（历史快照，审计不丢）；
                # borrower 写申请人引用（三期新增，scope=incoming 用它一层查询）
                BorrowRecord.objects.create(
                    book=book,
                    borrower_name=borrow_request.requester.username,
                    borrower=borrow_request.requester,
                    due_date=borrow_request.due_date,
                    request=borrow_request,
                )
                # 不再写 book.borrow_status：状态由记录派生，批准借出即自动 borrowed

                # 约束保证一书同时仅一条在借：批准后其余 pending 永不可能再被批准，
                # 批量拒绝给每个申请者确定终态；decided_by 留空 = 系统自动拒绝，与手动拒绝可区分
                other_pending = BorrowRequest.objects.filter(
                    book=book, status=BorrowRequest.STATUS_PENDING
                ).exclude(pk=borrow_request.pk)
                # 先取 (申请人ID, 申请ID) 再批量更新：update 不返回行，逐人通知需提前定位
                auto_rejected = list(other_pending.values_list("requester_id", "pk"))
                other_pending.update(
                    status=BorrowRequest.STATUS_REJECTED,
                    decided_at=timezone.now(),
                    updated_at=timezone.now(),
                )
                # v0.4.1：批准结果通知申请人；其余 pending 申请人各收自动拒绝通知（全部同事务）
                push_notification(
                    recipient=borrow_request.requester_id,
                    notification_type=Notification.TYPE_BORROW_REQUEST_APPROVED,
                    content=f"你的《{book.book_name}》借阅申请已批准，请按时归还",
                    target_type="borrow_request",
                    target_id=borrow_request.request_id,
                )
                for requester_id, rejected_id in auto_rejected:
                    push_notification(
                        recipient=requester_id,
                        notification_type=Notification.TYPE_BORROW_REQUEST_REJECTED,
                        content=f"你申请借阅的《{book.book_name}》已被他人借出",
                        target_type="borrow_request",
                        target_id=rejected_id,
                    )
        except IntegrityError:
            # 应用层校验被并发穿透时，DB 部分唯一约束兜底，转译为友好 400
            return Response({"detail": "该书已被借出，无法批准"}, status=status.HTTP_400_BAD_REQUEST)
        # CAS 通过 queryset.update 修改，内存对象已过期，回库重读以保证序列化最新状态
        borrow_request.refresh_from_db()
        return Response(BorrowRequestOutSerializer(borrow_request).data, status=status.HTTP_200_OK)

class BorrowRequestRejectView(APIView):
    """拒绝申请：CAS 抢占处理权，记录拒绝原因与处理人"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="拒绝借阅申请", request=BorrowRequestRejectSerializer, responses=BorrowRequestOutSerializer)
    def post(self, request, request_id: int):
        borrow_request = get_object_or_404(
            BorrowRequest.objects.select_related("book", "requester"),
            request_id=request_id,
            book__owner=request.user,
        )
        if borrow_request.status != BorrowRequest.STATUS_PENDING:
            return Response({"detail": "该申请已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)

        serializer = BorrowRequestRejectSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        reject_reason = serializer.validated_data.get("reject_reason") or ""

        # 同批准：CAS 把判断与写入合成一条 SQL，拒绝虽幂等但写法统一
        updated = BorrowRequest.objects.filter(
            pk=borrow_request.pk, status=BorrowRequest.STATUS_PENDING
        ).update(
            status=BorrowRequest.STATUS_REJECTED,
            decided_at=timezone.now(),
            decided_by=request.user,
            reject_reason=reject_reason,
            updated_at=timezone.now(),
        )
        if updated == 0:
            return Response({"detail": "该申请已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)
        # v0.4.1：通知申请人，CAS 成功后才通知
        push_notification(
            recipient=borrow_request.requester_id,
            notification_type=Notification.TYPE_BORROW_REQUEST_REJECTED,
            content=f"书主拒绝了你借《{borrow_request.book.book_name}》的申请：{reject_reason or '未填写原因'}",
            target_type="borrow_request",
            target_id=borrow_request.request_id,
        )
        borrow_request.refresh_from_db()
        return Response(BorrowRequestOutSerializer(borrow_request).data, status=status.HTTP_200_OK)

class BorrowRequestCancelView(APIView):
    """撤回申请：仅申请人，CAS（Review item 19③）"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="撤回借阅申请", request=None, responses=BorrowRequestOutSerializer)
    def post(self, request, request_id: int):
        # requester=me 归属条件：申请不存在 / 不是我的申请 → 统一 404（IDOR 防护）
        borrow_request = get_object_or_404(
            BorrowRequest, request_id=request_id, requester=request.user,
        )
        if borrow_request.status != BorrowRequest.STATUS_PENDING:
            return Response({"detail": "该申请已处理，不能撤回"}, status=status.HTTP_400_BAD_REQUEST)

        # CAS：撤回是申请人自己处理自己的申请，decided_by 设为申请人（与自动批量拒绝的 NULL 可区分）
        updated = BorrowRequest.objects.filter(
            pk=borrow_request.pk, requester=request.user, status=BorrowRequest.STATUS_PENDING
        ).update(
            status=BorrowRequest.STATUS_CANCELLED,
            decided_at=timezone.now(),
            decided_by=request.user,
            updated_at=timezone.now(),
        )
        if updated == 0:
            return Response({"detail": "该申请已处理，不能撤回"}, status=status.HTTP_400_BAD_REQUEST)
        # 不生成借阅记录、不改书状态：撤回是申请人主动放弃，书主无需操作
        borrow_request.refresh_from_db()
        return Response(BorrowRequestOutSerializer(borrow_request).data, status=status.HTTP_200_OK)