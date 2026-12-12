
# D:\project\Python\MyLibrary\app\tests\test_borrow_request_cancel.py
from django.urls import reverse
from rest_framework import status

from app.models.borrow import BorrowRecord
from app.models.borrow_request import BorrowRequest
from app.tests.test_borrow_request import BorrowRequestTestBase

class BorrowRequestCancelAPITests(BorrowRequestTestBase):
    """撤回借阅申请（三期新增，Review item 19③）"""

    def cancel(self, request_id):
        return self.client.post(reverse('borrow-request-cancel', args=[request_id]), format='json')

    def setUp(self):
        super().setUp()
        # bob 发起一条待处理申请
        self.auth_as(self.user_b)
        self.req_id = self.apply().data['request_id']

    def test_cancel_success_returns_200(self):
        resp = self.cancel(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['status'], BorrowRequest.STATUS_CANCELLED)
        # 撤回是申请人自己处理自己的申请 → decided_by = 申请人（与自动批量拒绝的 NULL 可区分）
        self.assertEqual(resp.data['decided_by'], self.user_b.pk)
        self.assertIsNotNone(resp.data['decided_at'])

    def test_cancel_does_not_create_record_or_change_book(self):
        self.cancel(self.req_id)
        self.assertFalse(BorrowRecord.objects.filter(request_id=self.req_id).exists())
        # v0.4.0：撤回不产生记录，派生状态保持 available（从出参断言）
        self.assertFalse(BorrowRecord.objects.filter(book=self.public_book).exists())
        resp = self.client.get(reverse('book-detail', args=[self.public_book.book_id]))
        self.assertEqual(resp.data['borrow_status'], 'available')

    def test_cancel_after_cancelled_can_reapply(self):
        # 约束只锁 pending：撤回后可重新申请，不会被永久卡住
        self.cancel(self.req_id)
        resp = self.apply()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(BorrowRequest.objects.filter(requester=self.user_b).count(), 2)

    def test_cancel_approved_returns_400(self):
        self.auth_as(self.user_a)
        self.approve(self.req_id)
        self.auth_as(self.user_b)
        resp = self.cancel(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '该申请已处理，不能撤回')

    def test_cancel_rejected_returns_400(self):
        self.auth_as(self.user_a)
        self.reject(self.req_id)
        self.auth_as(self.user_b)
        resp = self.cancel(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cancel_not_my_request_returns_404(self):
        # carol 撤回 bob 的申请 → 不是我的 → 404（IDOR 防护）
        self.auth_as(self.user_c)
        resp = self.cancel(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_cancel_nonexistent_returns_404(self):
        self.auth_as(self.user_b)
        resp = self.cancel(99999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_cancel_without_token_401(self):
        self.client.credentials()
        resp = self.cancel(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)
