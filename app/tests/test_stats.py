from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from app.models import Book, BorrowRecord, BorrowRequest, FriendRequest, Friendship, User

class StatsTestBase(APITestCase):
    """统计接口测试基类：alice/bob 两用户，封装登录态切换"""

    @classmethod
    def setUpTestData(cls):
        cls.alice = User.objects.create_user(username='alice', password='test12345')
        cls.bob = User.objects.create_user(username='bob', password='test12345')

    def setUp(self):
        super().setUp()
        self.auth_as(self.alice)

    def auth_as(self, user):
        token = str(RefreshToken.for_user(user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

    def get_stats(self):
        return self.client.get(reverse('stats-overview'))

class StatsOverviewEmptyTests(StatsTestBase):
    """空数据：所有计数为 0"""

    def test_without_token_401(self):
        self.client.credentials()
        resp = self.get_stats()
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)

    def test_empty_data_all_zero(self):
        resp = self.get_stats()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data
        self.assertEqual(data['book_total'], 0)
        self.assertEqual(data['book_borrowed'], 0)
        self.assertEqual(data['lending_active'], 0)
        self.assertEqual(data['lending_returned'], 0)
        self.assertEqual(data['borrowing_active'], 0)
        self.assertEqual(data['friend_count'], 0)
        self.assertEqual(data['pending_friend_request'], 0)
        self.assertEqual(data['pending_borrow_request'], 0)

class StatsOverviewFullTests(StatsTestBase):
    """造全场景数据，验证 8 个字段正确且按用户隔离"""

    def setUp(self):
        super().setUp()
        # alice 的 3 本书：2 本 available，1 本 borrowed
        self.alice_book1 = Book.objects.create(book_name='三体', author='刘慈欣', owner=self.alice, library=self.alice.libraries.get(is_default=True))
        self.alice_book2 = Book.objects.create(book_name='活着', author='余华', owner=self.alice, library=self.alice.libraries.get(is_default=True))
        self.alice_book3 = Book.objects.create(book_name='围城', author='钱钟书', owner=self.alice, library=self.alice.libraries.get(is_default=True), borrow_status='borrowed')
        # bob 的 1 本书
        self.bob_book = Book.objects.create(book_name='百年孤独', author='马尔克斯', owner=self.bob, library=self.bob.libraries.get(is_default=True))

        # lending：alice 的书被借出——1 条在借、1 条已归还
        BorrowRecord.objects.create(book=self.alice_book3, borrower_name='张三', return_date=None)
        from django.utils import timezone
        BorrowRecord.objects.create(book=self.alice_book1, borrower_name='李四', return_date=timezone.localdate())

        # borrowing：alice 借入未归还（borrower=alice，书是 bob 的）。
        # 注意：这条记录同时让 bob 的 lending_active=1（bob 把书借给了 alice，未归还），
        # 与真实语义一致——切换到 bob 时必须计入，不能断言为 0。
        BorrowRecord.objects.create(book=self.bob_book, borrower_name='bob', borrower=self.alice, return_date=None)
        # 保持 book.borrow_status 与在借记录语义一致（真实借出流程会同步置 borrowed）
        self.bob_book.borrow_status = 'borrowed'
        self.bob_book.save(update_fields=['borrow_status'])

        # 好友：alice ↔ bob
        a_id, b_id = sorted([self.alice.pk, self.bob.pk])
        Friendship.objects.create(user_a_id=a_id, user_b_id=b_id)

        # 我收到的待处理好友请求：bob → alice，pending
        FriendRequest.objects.create(requester=self.bob, addressee=self.alice, status=FriendRequest.STATUS_PENDING)
        # 非 pending 的不应计入
        FriendRequest.objects.create(requester=self.bob, addressee=self.alice, status=FriendRequest.STATUS_REJECTED, decided_at=timezone.now())

        # 我收到的待处理借阅申请：bob 申请借 alice 的书，pending
        BorrowRequest.objects.create(book=self.alice_book2, requester=self.bob, status=BorrowRequest.STATUS_PENDING)

    def test_all_fields_correct(self):
        resp = self.get_stats()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data
        self.assertEqual(data['book_total'], 3)               # alice 的 3 本书
        self.assertEqual(data['book_borrowed'], 1)            # alice_book3 状态 borrowed
        self.assertEqual(data['lending_active'], 1)           # alice 的书在借未还
        self.assertEqual(data['lending_returned'], 1)         # alice 的书累计已还
        self.assertEqual(data['borrowing_active'], 1)         # alice 借入未还
        self.assertEqual(data['friend_count'], 1)             # alice 有 1 个好友
        self.assertEqual(data['pending_friend_request'], 1)   # 仅 pending 计入
        self.assertEqual(data['pending_borrow_request'], 1)   # 仅 pending 计入

    def test_data_isolation_switch_to_bob(self):
        """切换到 bob，看到的是 bob 自己的数据，不含 alice 的"""
        self.auth_as(self.bob)
        resp = self.get_stats()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        data = resp.data
        self.assertEqual(data['book_total'], 1)               # bob 只有 1 本书
        self.assertEqual(data['book_borrowed'], 1)            # bob_book 状态 borrowed（且不被 alice 计入）
        self.assertEqual(data['lending_active'], 1)           # bob 把书借给了 alice，未归还
        self.assertEqual(data['lending_returned'], 0)
        self.assertEqual(data['borrowing_active'], 0)         # bob 没借入
        self.assertEqual(data['friend_count'], 1)             # 好友关系无向，bob 也看到 1
        self.assertEqual(data['pending_friend_request'], 0)   # 待处理请求是发给 alice 的
        self.assertEqual(data['pending_borrow_request'], 0)   # 待处理申请是发给 alice 的