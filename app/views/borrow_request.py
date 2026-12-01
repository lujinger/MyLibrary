from django.db import IntegrityError, transaction
from django.db.models import Q
from django.shortcuts import get_object_or_404
from django.utils import timezone
from drf_spectacular.utils import OpenApiParameter, extend_schema
from rest_framework import status
from rest_framework.permissions import IsAuthenticated
from rest_framework.response import Response
from rest_framework.views import APIView

from app.models import Book, BorrowRecord, BorrowRequest
from app.serializers.borrow_request import (
    BorrowRequestCreateSerializer,
    BorrowRequestOutSerializer,
    BorrowRequestListOutSerializer,
)

def _parse_page(request):
    try:
        page = max(int(request.query_params.get("page", 1)), 1)
        page_size = min(max(int(request.query_params.get("page_size", 10)), 1), 50)
    except ValueError:
        return None, None
    return page, page_size

def _apply_status_filter(request, queryset):
    status_filter = request.query_params.get("status")
    if not status_filter:
        return queryset, None
    if status_filter not in ("pending", "approved", "rejected"):
        return None, Response({"detail": "status 参数只支持 pending / approved / rejected"},
                              status=status.HTTP_400_BAD_REQUEST)
    return queryset.filter(status=status_filter), None

class BorrowRequestCreateView(APIView):
    """发起借阅申请（借他人的书）"""

    permission_classes = [IsAuthenticated]

    @extend_schema(
        summary="发起借阅申请",
        description="书须对申请者可见；自己的书、在借的书、已有pending申请均返回400",
        request=BorrowRequestCreateSerializer, responses=BorrowRequestOutSerializer,
    )
    def post(self, request):
        # book_id 与 book 模块的 library_id 同理：不在序列化器白名单，从原始请求数据读取
        book_id = request.data.get("book_id")
        if book_id is None:
            return Response({"book_id": ["该字段是必填项。"]}, status=status.HTTP_400_BAD_REQUEST)
        try:
            book_id = int(book_id)
        except (TypeError, ValueError):
            return Response({"detail": "book_id 必须是整数"}, status=status.HTTP_400_BAD_REQUEST)

        # 校验顺序即契约语义：先可见性（404 不泄露存在性），后业务规则（400 说明原因）
        book = get_object_or_404(Book, Q(owner=request.user) | Q(permission="public"), book_id=book_id)
        if book.owner_id == request.user.pk:
            return Response({"detail": "不能申请借阅自己的图书"}, status=status.HTTP_400_BAD_REQUEST)
        if book.borrow_status != "available":
            return Response({"detail": "该书当前已借出，暂不接受申请"}, status=status.HTTP_400_BAD_REQUEST)
        if BorrowRequest.objects.filter(book=book, requester=request.user,
                                        status=BorrowRequest.STATUS_PENDING).exists():
            return Response({"detail": "你已有一条待处理的申请，请等待处理"}, status=status.HTTP_400_BAD_REQUEST)

        serializer = BorrowRequestCreateSerializer(data=request.data)
        serializer.is_valid(raise_exception=True)
        try:
            borrow_request = serializer.save(book=book, requester=request.user)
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
            OpenApiParameter(name="status", description="pending/approved/rejected，不传返回全部", required=False, type=str),
            OpenApiParameter(name="page", description="页码，默认1", required=False, type=int),
            OpenApiParameter(name="page_size", description="每页数量，默认10，最大50", required=False, type=int),
        ],
        responses=BorrowRequestListOutSerializer,
    )
    def get(self, request):
        page, page_size = _parse_page(request)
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
    """批准申请：事务内把"意图"翻译成"事实"（生成借阅记录 + 置书已借出 + 拒绝其余pending）"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="批准借阅申请", request=None, responses=BorrowRequestOutSerializer)
    def post(self, request, request_id: int):
        # book__owner 跨表条件：申请不存在 / 书不是我的 -> 统一 404（IDOR 防护）
        borrow_request = get_object_or_404(
            BorrowRequest.objects.select_related("book", "requester"),
            request_id=request_id,
            book__owner=request.user,
        )
        if borrow_request.status != BorrowRequest.STATUS_PENDING:
            return Response({"detail": "该申请已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)
        book = borrow_request.book
        if book.borrow_status != "available":
            return Response({"detail": "该书已被借出，无法批准"}, status=status.HTTP_400_BAD_REQUEST)

        try:
            with transaction.atomic():
                borrow_request.status = BorrowRequest.STATUS_APPROVED
                borrow_request.decided_at = timezone.now()
                borrow_request.save(update_fields=["status", "decided_at", "updated_at"])

                # borrower_name 取申请人用户名（申请人是系统用户，与一期手工登记的自由文本不同）
                BorrowRecord.objects.create(
                    book=book,
                    borrower_name=borrow_request.requester.username,
                    due_date=borrow_request.due_date,
                    request=borrow_request,
                )
                book.borrow_status = "borrowed"
                book.save(update_fields=["borrow_status"])

                # 约束保证一书同时仅一条在借：批准后其余 pending 永不可能再被批准，
                # 批量拒绝给每个申请者确定终态，避免永久挂起
                BorrowRequest.objects.filter(book=book, status=BorrowRequest.STATUS_PENDING)\
                    .exclude(pk=borrow_request.pk).update(
                        status=BorrowRequest.STATUS_REJECTED,
                        decided_at=timezone.now(),
                        updated_at=timezone.now(),
                    )
        except IntegrityError:
            # 与一期一致：应用层校验被并发穿透时，DB 部分唯一约束兜底，转译为友好 400
            return Response({"detail": "该书已被借出，无法批准"}, status=status.HTTP_400_BAD_REQUEST)
        return Response(BorrowRequestOutSerializer(borrow_request).data, status=status.HTTP_200_OK)

class BorrowRequestRejectView(APIView):
    """拒绝申请：单行状态更新，无书状态变更"""

    permission_classes = [IsAuthenticated]

    @extend_schema(summary="拒绝借阅申请", request=None, responses=BorrowRequestOutSerializer)
    def post(self, request, request_id: int):
        borrow_request = get_object_or_404(
            BorrowRequest.objects.select_related("book", "requester"),
            request_id=request_id,
            book__owner=request.user,
        )
        if borrow_request.status != BorrowRequest.STATUS_PENDING:
            return Response({"detail": "该申请已处理，不能重复操作"}, status=status.HTTP_400_BAD_REQUEST)
        borrow_request.status = BorrowRequest.STATUS_REJECTED
        borrow_request.decided_at = timezone.now()
        borrow_request.save(update_fields=["status", "decided_at", "updated_at"])
        return Response(BorrowRequestOutSerializer(borrow_request).data, status=status.HTTP_200_OK)