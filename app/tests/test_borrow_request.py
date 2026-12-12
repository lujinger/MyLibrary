
# D:\project\Python\MyLibrary\app\tests\test_borrow_request.py
from datetime import timedelta

from django.urls import reverse
from django.utils import timezone
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from app.models.user import User
from app.models.book import Book
from app.models.library import Library
from app.models.borrow import BorrowRecord
from app.models.borrow_request import BorrowRequest

class BorrowRequestTestBase(APITestCase):
    """借阅申请审批流测试基类：alice 是书主，bob/carol 是申请者"""

    @classmethod
    def setUpTestData(cls):
        cls.user_a = User.objects.create_user(username='alice', password='test12345')
        cls.user_b = User.objects.create_user(username='bob', password='test12345')
        cls.user_c = User.objects.create_user(username='carol', password='test12345')
        # 注册信号保证每个用户有默认馆；alice 的一本公开书供他人申请
        library_a = Library.objects.get(owner=cls.user_a, is_default=True)
        cls.public_book = Book.objects.create(
            book_name='三体', author='刘慈欣', owner=cls.user_a, library=library_a)

    def setUp(self):
        super().setUp()
        self.auth_as(self.user_a)

    def auth_as(self, user):
        token = str(RefreshToken.for_user(user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

    def apply(self, book_id=None, **overrides):
        payload = {'book_id': book_id or self.public_book.book_id}
        payload.update(overrides)
        return self.client.post(reverse('borrow-request-create'), payload, format='json')

    def approve(self, request_id):
        return self.client.post(reverse('borrow-request-approve', args=[request_id]), format='json')

    def reject(self, request_id, reason=None):
        payload = {'reject_reason': reason} if reason else {}
        return self.client.post(reverse('borrow-request-reject', args=[request_id]), payload, format='json')

class BorrowRequestCreateAPITests(BorrowRequestTestBase):
    """发起借阅申请"""

    def test_create_without_token_401(self):
        self.client.credentials()
        resp = self.apply()
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(BorrowRequest.objects.count(), 0)

    def test_create_success_returns_201(self):
        self.auth_as(self.user_b)
        resp = self.apply(message='想借两周')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data['status'], BorrowRequest.STATUS_PENDING)
        self.assertEqual(resp.data['book'], self.public_book.book_id)
        self.assertEqual(resp.data['requester'], self.user_b.pk)
        self.assertEqual(resp.data['message'], '想借两周')

    def test_create_own_book_returns_400(self):
        resp = self.apply()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '不能申请借阅自己的图书')
        self.assertEqual(BorrowRequest.objects.count(), 0)

    def test_create_private_book_returns_404(self):
        # alice 建一本 private 书，bob 申请不可见 → 404（不泄露存在性）
        private_id = self.create_private_book_for_a()
        self.auth_as(self.user_b)
        resp = self.apply(book_id=private_id)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_create_nonexistent_book_returns_404(self):
        self.auth_as(self.user_b)
        resp = self.apply(book_id=99999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_create_borrowed_book_returns_400(self):
        self.auth_as(self.user_b)
        req_id = self.apply().data['request_id']
        self.auth_as(self.user_a)
        self.approve(req_id)  # 书已借出
        # 归还前再申请应被拦
        self.auth_as(self.user_c)
        resp = self.apply()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '该书当前已借出，暂不接受申请')

    def test_create_duplicate_pending_returns_400(self):
        self.auth_as(self.user_b)
        self.apply()
        resp = self.apply()
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '你已有一条待处理的申请，请等待处理')
        self.assertEqual(BorrowRequest.objects.filter(requester=self.user_b).count(), 1)

    def test_create_after_rejected_can_reapply(self):
        # 约束只锁 pending：被拒绝后应能重新申请（不会被永久卡住）
        self.auth_as(self.user_b)
        req_id = self.apply().data['request_id']
        self.auth_as(self.user_a)
        self.reject(req_id)
        self.auth_as(self.user_b)
        resp = self.apply()
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_create_past_due_date_returns_400(self):
        self.auth_as(self.user_b)
        yesterday = (timezone.localdate() - timedelta(days=1)).isoformat()
        resp = self.apply(due_date=yesterday)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('due_date', resp.data)

    def test_create_missing_book_id_returns_400(self):
        self.auth_as(self.user_b)
        resp = self.client.post(reverse('borrow-request-create'), {'message': 'x'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('book_id', resp.data)

    def test_create_book_id_not_int_returns_400(self):
        self.auth_as(self.user_b)
        resp = self.apply(book_id='abc')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def create_private_book_for_a(self):
        library_a = Library.objects.get(owner=self.user_a, is_default=True)
        book = Book.objects.create(
            book_name='私密书', author='佚名', owner=self.user_a,
            library=library_a, permission='private')
        return book.book_id

class BorrowRequestSentListAPITests(BorrowRequestTestBase):
    """我发出的申请列表"""

    def test_sent_returns_own_requests(self):
        self.auth_as(self.user_b)
        self.apply()
        resp = self.client.get(reverse('borrow-request-sent'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 1)

    def test_sent_others_not_included(self):
        self.auth_as(self.user_b)
        self.apply()
        self.auth_as(self.user_a)
        resp = self.client.get(reverse('borrow-request-sent'))
        self.assertEqual(resp.data['total'], 0)

    def test_sent_status_filter(self):
        self.auth_as(self.user_b)
        req_id = self.apply().data['request_id']
        self.auth_as(self.user_a)
        self.approve(req_id)
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('borrow-request-sent'), {'status': 'approved'})
        self.assertEqual(resp.data['total'], 1)
        resp = self.client.get(reverse('borrow-request-sent'), {'status': 'pending'})
        self.assertEqual(resp.data['total'], 0)

    def test_sent_invalid_status_returns_400(self):
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('borrow-request-sent'), {'status': 'weird'})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

class BorrowRequestReceivedListAPITests(BorrowRequestTestBase):
    """我收到的申请列表（IDOR：只能看到发给我书的）"""

    def test_received_returns_for_my_books(self):
        self.auth_as(self.user_b)
        self.apply()
        self.auth_as(self.user_a)
        resp = self.client.get(reverse('borrow-request-received'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 1)

    def test_received_not_visible_to_requester(self):
        self.auth_as(self.user_b)
        self.apply()
        # bob 自己没有书，收到列表应为空（不能偷看发给别人的）
        resp = self.client.get(reverse('borrow-request-received'))
        self.assertEqual(resp.data['total'], 0)

class BorrowRequestApproveAPITests(BorrowRequestTestBase):
    """批准申请"""

    def setUp(self):
        super().setUp()
        self.auth_as(self.user_b)
        self.req_id = self.apply().data['request_id']
        self.auth_as(self.user_a)

    def test_approve_success_returns_200(self):
        resp = self.approve(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['status'], BorrowRequest.STATUS_APPROVED)
        self.assertEqual(resp.data['decided_by'], self.user_a.pk)
        self.assertIsNotNone(resp.data['decided_at'])

    def test_approve_creates_borrow_record(self):
        self.approve(self.req_id)
        record = BorrowRecord.objects.get(book=self.public_book)
        self.assertEqual(record.borrower_name, self.user_b.username)
        self.assertEqual(record.request_id, self.req_id)  # 审批流记录带来源关联

    def test_approve_sets_book_borrowed(self):
        self.approve(self.req_id)
        # v0.4.0：状态由未归还记录派生（不再读已删除的 borrow_status 字段）
        self.assertTrue(BorrowRecord.objects.filter(
            book=self.public_book, return_date__isnull=True).exists())
        resp = self.client.get(reverse('book-detail', args=[self.public_book.book_id]))
        self.assertEqual(resp.data['borrow_status'], 'borrowed')

    def test_approve_auto_rejects_other_pending(self):
        # carol 也申请同一本书
        self.auth_as(self.user_c)
        carol_req_id = self.apply().data['request_id']
        self.auth_as(self.user_a)
        self.approve(self.req_id)
        carol_req = BorrowRequest.objects.get(pk=carol_req_id)
        self.assertEqual(carol_req.status, BorrowRequest.STATUS_REJECTED)
        # 自动拒绝的 decided_by 为空，与手动拒绝可区分
        self.assertIsNone(carol_req.decided_by_id)

    def test_approve_duplicate_returns_400(self):
        self.approve(self.req_id)
        resp = self.approve(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '该申请已处理，不能重复操作')

    def test_approve_borrowed_book_returns_400(self):
        self.approve(self.req_id)  # 书已借出
        # 绕过申请接口直接插一条 carol 的 pending（模拟脏数据）
        dirty = BorrowRequest.objects.create(
            book=self.public_book, requester=self.user_c, status=BorrowRequest.STATUS_PENDING)
        resp = self.approve(dirty.request_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '该书已被借出，无法批准')

    def test_approve_own_request_returns_400(self):
        # 防御脏数据：插入 requester=书主 的 pending，批准应被拦
        dirty = BorrowRequest.objects.create(
            book=self.public_book, requester=self.user_a, status=BorrowRequest.STATUS_PENDING)
        resp = self.approve(dirty.request_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '不能批准自己的借阅申请')

    def test_approve_others_book_returns_404(self):
        # bob 不是书主，无权批准发给 alice 书的申请
        self.auth_as(self.user_b)
        resp = self.approve(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_approve_nonexistent_returns_404(self):
        resp = self.approve(99999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

class BorrowRequestRejectAPITests(BorrowRequestTestBase):
    """拒绝申请"""

    def setUp(self):
        super().setUp()
        self.auth_as(self.user_b)
        self.req_id = self.apply().data['request_id']
        self.auth_as(self.user_a)

    def test_reject_success_with_reason(self):
        resp = self.reject(self.req_id, reason='书不外借')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['status'], BorrowRequest.STATUS_REJECTED)
        self.assertEqual(resp.data['reject_reason'], '书不外借')
        self.assertEqual(resp.data['decided_by'], self.user_a.pk)

    def test_reject_without_reason(self):
        resp = self.reject(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['reject_reason'], '')

    def test_reject_does_not_change_book_status(self):
        self.reject(self.req_id)
        # v0.4.0：拒绝不产生记录，派生状态保持 available（从出参断言）
        self.assertFalse(BorrowRecord.objects.filter(book=self.public_book).exists())
        resp = self.client.get(reverse('book-detail', args=[self.public_book.book_id]))
        self.assertEqual(resp.data['borrow_status'], 'available')

    def test_reject_duplicate_returns_400(self):
        self.reject(self.req_id)
        resp = self.reject(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_reject_others_book_returns_404(self):
        self.auth_as(self.user_b)
        resp = self.reject(self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

class BorrowScopeIncomingTests(BorrowRequestTestBase):
    """GET /borrow 的 scope=incoming：我借入的记录"""

    def test_incoming_returns_borrowed_records(self):
        self.auth_as(self.user_b)
        req_id = self.apply().data['request_id']
        self.auth_as(self.user_a)
        self.approve(req_id)
        # bob 借入列表应出现这条记录
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('borrow-list'), {'scope': 'incoming'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 1)
        self.assertEqual(resp.data['items'][0]['book'], self.public_book.book_id)

    def test_outgoing_default_unchanged(self):
        # 默认 scope=outgoing 仍是“我的书被借出的记录”，一期行为不变
        self.auth_as(self.user_b)
        req_id = self.apply().data['request_id']
        self.auth_as(self.user_a)
        self.approve(req_id)
        resp = self.client.get(reverse('borrow-list'))
        self.assertEqual(resp.data['total'], 1)
