# D:\project\Python\MyLibrary\app\tests\test_friend.py
from django.urls import reverse
from rest_framework import status
from rest_framework.test import APITestCase
from rest_framework_simplejwt.tokens import RefreshToken

from app.models.user import User
from app.models.book import Book
from app.models.library import Library
from app.models.friend import FriendRequest, Friendship
from app.utils import friend_ids

class FriendTestBase(APITestCase):
    """好友体系测试基类：alice / bob / carol 三个用户"""

    @classmethod
    def setUpTestData(cls):
        cls.user_a = User.objects.create_user(username='alice', password='test12345')
        cls.user_b = User.objects.create_user(username='bob', password='test12345')
        cls.user_c = User.objects.create_user(username='carol', password='test12345')

    def setUp(self):
        super().setUp()
        self.auth_as(self.user_a)

    def auth_as(self, user):
        token = str(RefreshToken.for_user(user).access_token)
        self.client.credentials(HTTP_AUTHORIZATION=f'Bearer {token}')

    # ---------- 操作助手 ----------
    def send_request(self, requester, addressee, **overrides):
        self.auth_as(requester)
        payload = {'addressee_id': addressee.pk}
        payload.update(overrides)
        return self.client.post(reverse('friend-request-create'), payload, format='json')

    def accept_request(self, addressee, request_id):
        self.auth_as(addressee)
        return self.client.post(reverse('friend-request-accept', args=[request_id]), format='json')

    def reject_request(self, addressee, request_id, reason=None):
        self.auth_as(addressee)
        payload = {'reject_reason': reason} if reason else {}
        return self.client.post(reverse('friend-request-reject', args=[request_id]), payload, format='json')

    def cancel_request(self, requester, request_id):
        self.auth_as(requester)
        return self.client.post(reverse('friend-request-cancel', args=[request_id]), format='json')

    def make_friends(self, x, y):
        """x 发起、y 接受，建立好友关系（断言成功）"""
        resp = self.send_request(x, y)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        req_id = resp.data['request_id']
        resp = self.accept_request(y, req_id)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def create_book(self, owner, **overrides):
        library = Library.objects.get(owner=owner, is_default=True)
        payload = {'book_name': '测试书', 'author': '测试作者', 'owner': owner, 'library': library}
        payload.update(overrides)
        return Book.objects.create(**payload)

class FriendRequestCreateAPITests(FriendTestBase):
    """发起好友请求"""

    def test_create_without_token_401(self):
        # 不能用 send_request()：该助手第一行会 self.auth_as(requester)，
        # 覆盖掉这里刚清除的凭证，导致请求带着 token 成功（201）。
        # 未认证场景必须手动发请求，让 IsAuthenticated 拦截返回 401。
        self.client.credentials()
        resp = self.client.post(
            reverse('friend-request-create'),
            {'addressee_id': self.user_b.pk}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_401_UNAUTHORIZED)
        self.assertEqual(FriendRequest.objects.count(), 0)

    def test_create_success_returns_201(self):
        # 回归用例：序列化器改为 ModelSerializer 后，save() 必须能正常落库（否则抛 NotImplementedError）
        resp = self.send_request(self.user_a, self.user_b, message='想加好友')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data['status'], FriendRequest.STATUS_PENDING)
        self.assertEqual(resp.data['requester'], self.user_a.pk)
        self.assertEqual(resp.data['addressee'], self.user_b.pk)
        self.assertEqual(resp.data['message'], '想加好友')

    def test_create_message_optional(self):
        resp = self.send_request(self.user_a, self.user_b)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        self.assertEqual(resp.data['message'], '')

    def test_create_missing_addressee_id_returns_400(self):
        self.auth_as(self.user_a)
        resp = self.client.post(reverse('friend-request-create'), {'message': 'x'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('addressee_id', resp.data)

    def test_create_addressee_id_not_int_returns_400(self):
        self.auth_as(self.user_a)
        resp = self.client.post(reverse('friend-request-create'),
                                {'addressee_id': 'abc'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_create_nonexistent_addressee_returns_404(self):
        resp = self.client.post(reverse('friend-request-create'),
                                {'addressee_id': 99999}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_cannot_add_self_returns_400(self):
        resp = self.send_request(self.user_a, self.user_a)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '不能添加自己为好友')

    def test_already_friends_returns_400(self):
        self.make_friends(self.user_a, self.user_b)
        resp = self.send_request(self.user_a, self.user_b)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '你们已经是好友')

    def test_duplicate_pending_returns_400(self):
        self.send_request(self.user_a, self.user_b)
        resp = self.send_request(self.user_a, self.user_b)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '你已发送过好友请求，请等待处理')
        self.assertEqual(FriendRequest.objects.filter(requester=self.user_a).count(), 1)

    def test_after_rejected_can_resend(self):
        # 约束只锁 pending：被拒绝后可重新发起，不会被永久卡住
        resp = self.send_request(self.user_a, self.user_b)
        req_id = resp.data['request_id']
        self.reject_request(self.user_b, req_id)
        resp = self.send_request(self.user_a, self.user_b)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

class FriendRequestSentListAPITests(FriendTestBase):
    """我发出的好友请求列表"""

    def test_sent_returns_own_requests(self):
        self.send_request(self.user_a, self.user_b)
        resp = self.client.get(reverse('friend-request-sent'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 1)

    def test_sent_others_not_included(self):
        self.send_request(self.user_a, self.user_b)
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('friend-request-sent'))
        self.assertEqual(resp.data['total'], 0)

    def test_sent_status_filter(self):
        resp = self.send_request(self.user_a, self.user_b)
        self.accept_request(self.user_b, resp.data['request_id'])
        self.auth_as(self.user_a)
        resp = self.client.get(reverse('friend-request-sent'), {'status': 'accepted'})
        self.assertEqual(resp.data['total'], 1)
        resp = self.client.get(reverse('friend-request-sent'), {'status': 'pending'})
        self.assertEqual(resp.data['total'], 0)

    def test_sent_invalid_status_returns_400(self):
        resp = self.client.get(reverse('friend-request-sent'), {'status': 'weird'})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

class FriendRequestReceivedListAPITests(FriendTestBase):
    """我收到的好友请求（IDOR：只能看到发给我的）"""

    def test_received_returns_addressed_to_me(self):
        self.send_request(self.user_a, self.user_b)
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('friend-request-received'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 1)

    def test_received_not_visible_to_others(self):
        self.send_request(self.user_a, self.user_b)
        # carol 不是被申请人，看不到这条
        self.auth_as(self.user_c)
        resp = self.client.get(reverse('friend-request-received'))
        self.assertEqual(resp.data['total'], 0)

class FriendRequestAcceptAPITests(FriendTestBase):
    """接受好友请求：CAS + 事务建 Friendship"""

    def setUp(self):
        super().setUp()
        self.req_id = self.send_request(self.user_a, self.user_b).data['request_id']

    def test_accept_success_creates_friendship(self):
        resp = self.accept_request(self.user_b, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['status'], FriendRequest.STATUS_ACCEPTED)
        self.assertIsNotNone(resp.data['decided_at'])
        # 事务内建好友关系（无向，只一条）
        self.assertEqual(Friendship.objects.count(), 1)
        friendship = Friendship.objects.get()
        self.assertEqual(sorted([friendship.user_a_id, friendship.user_b_id]),
                         sorted([self.user_a.pk, self.user_b.pk]))
        # 双方互认好友
        self.assertIn(self.user_b.pk, friend_ids(self.user_a))
        self.assertIn(self.user_a.pk, friend_ids(self.user_b))

    def test_accept_duplicate_returns_400(self):
        self.accept_request(self.user_b, self.req_id)
        resp = self.accept_request(self.user_b, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(resp.data['detail'], '该请求已处理，不能重复操作')
        # CAS 幂等：不会重复建关系
        self.assertEqual(Friendship.objects.count(), 1)

    def test_accept_not_addressed_to_me_returns_404(self):
        # carol 接受发给 bob 的请求 → 404（IDOR 防护）
        resp = self.accept_request(self.user_c, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(Friendship.objects.count(), 0)

    def test_requester_cannot_accept_returns_404(self):
        # 发起人不能自己接受（addressee != me → 404）
        resp = self.accept_request(self.user_a, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_accept_already_rejected_returns_400(self):
        self.reject_request(self.user_b, self.req_id)
        resp = self.accept_request(self.user_b, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(Friendship.objects.count(), 0)

    def test_accept_nonexistent_returns_404(self):
        resp = self.accept_request(self.user_b, 99999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

class FriendRequestRejectAPITests(FriendTestBase):
    """拒绝好友请求"""

    def setUp(self):
        super().setUp()
        self.req_id = self.send_request(self.user_a, self.user_b).data['request_id']

    def test_reject_success_with_reason(self):
        resp = self.reject_request(self.user_b, self.req_id, reason='暂不添加')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['status'], FriendRequest.STATUS_REJECTED)
        self.assertEqual(resp.data['reject_reason'], '暂不添加')

    def test_reject_without_reason(self):
        resp = self.reject_request(self.user_b, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['reject_reason'], '')

    def test_reject_does_not_create_friendship(self):
        self.reject_request(self.user_b, self.req_id)
        self.assertEqual(Friendship.objects.count(), 0)

    def test_reject_duplicate_returns_400(self):
        self.reject_request(self.user_b, self.req_id)
        resp = self.reject_request(self.user_b, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_requester_cannot_reject_returns_404(self):
        resp = self.reject_request(self.user_a, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

class FriendRequestCancelAPITests(FriendTestBase):
    """撤回好友请求"""

    def setUp(self):
        super().setUp()
        self.req_id = self.send_request(self.user_a, self.user_b).data['request_id']

    def test_cancel_success_returns_200(self):
        resp = self.cancel_request(self.user_a, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['status'], FriendRequest.STATUS_CANCELLED)
        self.assertIsNotNone(resp.data['decided_at'])
        self.assertEqual(Friendship.objects.count(), 0)

    def test_cancel_after_cancelled_can_resend(self):
        self.cancel_request(self.user_a, self.req_id)
        resp = self.send_request(self.user_a, self.user_b)
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_addressee_cannot_cancel_returns_404(self):
        resp = self.cancel_request(self.user_b, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

    def test_cancel_already_accepted_returns_400(self):
        self.accept_request(self.user_b, self.req_id)
        resp = self.cancel_request(self.user_a, self.req_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_cancel_nonexistent_returns_404(self):
        resp = self.cancel_request(self.user_a, 99999)
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

class FriendListAndDeleteAPITests(FriendTestBase):
    """好友列表 + 删除好友"""

    def test_list_returns_friends_with_fields(self):
        self.make_friends(self.user_a, self.user_b)
        self.make_friends(self.user_a, self.user_c)
        self.auth_as(self.user_a)
        resp = self.client.get(reverse('friend-list'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 2)
        names = {item['username'] for item in resp.data['items']}
        self.assertEqual(names, {'bob', 'carol'})
        # 字段齐全：user_id / username / avatar_url
        item = resp.data['items'][0]
        self.assertIn('user_id', item)
        self.assertIn('avatar_url', item)

    def test_list_excludes_non_friends(self):
        self.make_friends(self.user_a, self.user_b)
        # carol 不是好友
        self.auth_as(self.user_a)
        resp = self.client.get(reverse('friend-list'))
        self.assertEqual(resp.data['total'], 1)
        self.assertEqual(resp.data['items'][0]['username'], 'bob')

    def test_list_keyword_search(self):
        self.make_friends(self.user_a, self.user_b)
        self.make_friends(self.user_a, self.user_c)
        self.auth_as(self.user_a)
        resp = self.client.get(reverse('friend-list'), {'keyword': 'bob'})
        self.assertEqual(resp.data['total'], 1)
        self.assertEqual(resp.data['items'][0]['username'], 'bob')

    def test_list_pagination(self):
        self.make_friends(self.user_a, self.user_b)
        self.make_friends(self.user_a, self.user_c)
        self.auth_as(self.user_a)
        resp = self.client.get(reverse('friend-list'), {'page_size': 1})
        self.assertEqual(resp.data['total'], 2)
        self.assertEqual(len(resp.data['items']), 1)

    def test_delete_friend_returns_204(self):
        self.make_friends(self.user_a, self.user_b)
        self.auth_as(self.user_a)
        resp = self.client.delete(reverse('friend-delete', args=[self.user_b.pk]))
        self.assertEqual(resp.status_code, status.HTTP_204_NO_CONTENT)
        self.assertEqual(Friendship.objects.count(), 0)
        # 列表不再包含 bob
        resp = self.client.get(reverse('friend-list'))
        self.assertEqual(resp.data['total'], 0)

    def test_delete_non_friend_returns_404(self):
        # carol 不是好友 → 404（不泄露 carol 是否存在，沿用 IDOR 原则）
        self.auth_as(self.user_a)
        resp = self.client.delete(reverse('friend-delete', args=[self.user_c.pk]))
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(Friendship.objects.count(), 0)

    def test_delete_friend_does_not_delete_friend_request_history(self):
        # 删除好友不回删 FriendRequest（保留历史，accepted 不触发约束）
        self.make_friends(self.user_a, self.user_b)
        self.auth_as(self.user_a)
        self.client.delete(reverse('friend-delete', args=[self.user_b.pk]))
        self.assertEqual(FriendRequest.objects.count(), 1)
        self.assertEqual(FriendRequest.objects.get().status, FriendRequest.STATUS_ACCEPTED)

class FriendBookVisibilityTests(FriendTestBase):
    """friends_only 三档可见性：详情 / 列表 scope=friends / 申请借阅"""

    def setUp(self):
        super().setUp()
        self.make_friends(self.user_a, self.user_b)
        # alice 三档各一本
        self.public_book = self.create_book(self.user_a, book_name='公开书', permission='public')
        self.friends_book = self.create_book(self.user_a, book_name='好友书', permission='friends_only')
        self.private_book = self.create_book(self.user_a, book_name='私密书', permission='private')

    def test_friend_can_read_friends_only_detail(self):
        # bob 是 alice 好友 → 可读 friends_only
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('book-detail', args=[self.friends_book.book_id]))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['book_name'], '好友书')

    def test_non_friend_cannot_read_friends_only_detail(self):
        # carol 不是好友 → friends_only 按 private 处理，404 不泄露存在性
        self.auth_as(self.user_c)
        resp_book = self.client.get(reverse('book-detail', args=[self.friends_book.book_id]))
        resp_missing = self.client.get(reverse('book-detail', args=[99999]))
        self.assertEqual(resp_book.status_code, status.HTTP_404_NOT_FOUND)
        self.assertEqual(resp_book.data, resp_missing.data)

    def test_friend_can_read_public_detail(self):
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('book-detail', args=[self.public_book.book_id]))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

    def test_scope_friends_returns_public_and_friends_only(self):
        # scope=friends 返回好友的 public + friends_only，不含 private，不含自己的书
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('book-list'), {'scope': 'friends'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 2)
        names = {item['book_name'] for item in resp.data['items']}
        self.assertEqual(names, {'公开书', '好友书'})

    def test_scope_friends_returns_empty_for_stranger(self):
        # carol 没有好友 → scope=friends 为空
        self.auth_as(self.user_c)
        resp = self.client.get(reverse('book-list'), {'scope': 'friends'})
        self.assertEqual(resp.data['total'], 0)

    def test_scope_friends_excludes_own_books(self):
        # bob 自己的书不出现在自己的 scope=friends 里
        self.create_book(self.user_b, book_name='bob自己的书', permission='public')
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('book-list'), {'scope': 'friends'})
        names = {item['book_name'] for item in resp.data['items']}
        self.assertNotIn('bob自己的书', names)

    def test_friend_can_apply_borrow_friends_only(self):
        # 好友可对 friends_only 书发起借阅申请（可见即可申请）
        self.auth_as(self.user_b)
        resp = self.client.post(reverse('borrow-request-create'),
                                {'book_id': self.friends_book.book_id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)

    def test_non_friend_cannot_apply_borrow_friends_only(self):
        # 非好友对 friends_only 书申请 → 404（不可见）
        self.auth_as(self.user_c)
        resp = self.client.post(reverse('borrow-request-create'),
                                {'book_id': self.friends_book.book_id}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)