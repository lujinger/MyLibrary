# D:\project\Python\MyLibrary\app\tests\test_notification.py
from datetime import timedelta

from django.db import transaction
from django.urls import reverse
from django.utils import timezone
from rest_framework import status

from app.models.borrow import BorrowRecord
from app.models.notification import Notification
from app.utils import push_notification
from app.tests.test_borrow import BorrowAPITestBase
from app.tests.test_borrow_request import BorrowRequestTestBase
from app.tests.test_friend import FriendTestBase

class FriendNotificationTests(FriendTestBase):
    """好友三事件的通知埋点（docs/09 §4.1）"""

    def test_send_request_notifies_addressee(self):
        resp = self.send_request(self.user_a, self.user_b, message='想交个朋友')
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        # 发起人自己不收通知，收件人是被申请人
        self.assertEqual(Notification.objects.filter(recipient=self.user_a).count(), 0)
        notice = Notification.objects.get(recipient=self.user_b)
        self.assertEqual(notice.notification_type, Notification.TYPE_FRIEND_REQUEST_RECEIVED)
        self.assertEqual(notice.content, f'{self.user_a.username} 请求添加你为好友：想交个朋友')
        self.assertEqual(notice.target_type, 'friend_request')
        self.assertEqual(notice.target_id, resp.data['request_id'])
        self.assertFalse(notice.is_read)

    def test_accept_request_notifies_requester(self):
        req_id = self.send_request(self.user_a, self.user_b).data['request_id']
        self.accept_request(self.user_b, req_id)
        # bob 的收件箱只有"收到申请"那 1 条，接受行为通知的是 alice
        self.assertEqual(Notification.objects.filter(recipient=self.user_b).count(), 1)
        notice = Notification.objects.get(recipient=self.user_a)
        self.assertEqual(notice.notification_type, Notification.TYPE_FRIEND_REQUEST_ACCEPTED)
        self.assertEqual(notice.content, f'{self.user_b.username} 已接受你的好友申请')
        self.assertEqual(notice.target_type, 'friend_request')
        self.assertEqual(notice.target_id, req_id)

    def test_reject_request_notifies_requester_with_reason(self):
        req_id = self.send_request(self.user_a, self.user_b).data['request_id']
        self.reject_request(self.user_b, req_id, reason='暂时不加')
        notice = Notification.objects.get(recipient=self.user_a)
        self.assertEqual(notice.notification_type, Notification.TYPE_FRIEND_REQUEST_REJECTED)
        self.assertEqual(notice.content, f'{self.user_b.username} 拒绝了你的好友申请：暂时不加')

class BorrowRequestNotificationTests(BorrowRequestTestBase):
    """借阅申请四事件 + 撤回零通知（docs/09 §4.2）"""

    def apply_as(self, user, **overrides):
        self.auth_as(user)
        return self.apply(**overrides).data['request_id']

    def test_apply_notifies_owner(self):
        # 显式传 message：验证申请理由被快照进通知文案（apply 默认不带 message）
        req_id = self.apply_as(self.user_b, message='想借两周')
        notice = Notification.objects.get(recipient=self.user_a)
        self.assertEqual(notice.notification_type, Notification.TYPE_BORROW_REQUEST_RECEIVED)
        self.assertEqual(notice.content, f'{self.user_b.username} 申请借阅《三体》：想借两周')
        self.assertEqual(notice.target_type, 'borrow_request')
        self.assertEqual(notice.target_id, req_id)

    def test_approve_notifies_requester(self):
        req_id = self.apply_as(self.user_b)
        self.auth_as(self.user_a)
        self.assertEqual(self.approve(req_id).status_code, status.HTTP_200_OK)
        notice = Notification.objects.get(recipient=self.user_b)
        self.assertEqual(notice.notification_type, Notification.TYPE_BORROW_REQUEST_APPROVED)
        self.assertEqual(notice.content, '你的《三体》借阅申请已批准，请按时归还')

    def test_manual_reject_notifies_requester_with_reason(self):
        req_id = self.apply_as(self.user_b)
        self.auth_as(self.user_a)
        self.assertEqual(self.reject(req_id, reason='书要留着自己看').status_code, status.HTTP_200_OK)
        notice = Notification.objects.get(recipient=self.user_b)
        self.assertEqual(notice.notification_type, Notification.TYPE_BORROW_REQUEST_REJECTED)
        self.assertEqual(notice.content, f'书主拒绝了你借《三体》的申请：书要留着自己看')

    def test_approve_auto_rejects_other_applicants_with_notification(self):
        # 最易遗漏的埋点：批准 bob 后，其余 pending 申请人 carol 收自动拒绝通知
        bob_req = self.apply_as(self.user_b)
        carol_req = self.apply_as(self.user_c)
        self.auth_as(self.user_a)
        self.approve(bob_req)
        approved = Notification.objects.get(
            recipient=self.user_b, notification_type=Notification.TYPE_BORROW_REQUEST_APPROVED)
        self.assertEqual(approved.target_id, bob_req)
        rejected = Notification.objects.get(
            recipient=self.user_c, notification_type=Notification.TYPE_BORROW_REQUEST_REJECTED)
        self.assertEqual(rejected.content, '你申请借阅的《三体》已被他人借出')
        # 自动拒绝通知指向 carol 自己的申请，不是 bob 的
        self.assertEqual(rejected.target_id, carol_req)

    def test_cancel_request_does_not_notify(self):
        req_id = self.apply_as(self.user_b)
        resp = self.client.post(reverse('borrow-request-cancel', args=[req_id]), format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # 申请时已通知书主 1 条；撤回本身不产生任何新通知
        notices = Notification.objects.filter(recipient=self.user_a)
        self.assertEqual(notices.count(), 1)
        self.assertEqual(notices.get().notification_type, Notification.TYPE_BORROW_REQUEST_RECEIVED)

class NotificationInboxTests(FriendTestBase):
    """收件箱契约与已读接口（docs/09 §3）"""

    def seed(self, user, count=1, **overrides):
        # 直接经 push_notification 造数据，聚焦收件箱契约本身
        payload = dict(
            recipient=user,
            notification_type=Notification.TYPE_FRIEND_REQUEST_RECEIVED,
            content='x 请求添加你为好友：hi',
            target_type='friend_request',
            target_id=1,
        )
        payload.update(overrides)
        return [push_notification(**payload) for _ in range(count)]

    def get_inbox(self, **params):
        return self.client.get(reverse('notification-list'), params)

    def test_inbox_contract_and_unread_filter(self):
        self.seed(self.user_a, 2)
        read_one = self.seed(self.user_a)[0]
        read_one.is_read = True
        read_one.save(update_fields=['is_read'])
        self.seed(self.user_b)  # 隔离性：他人通知不串台

        resp = self.get_inbox()
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 3)
        self.assertEqual(resp.data['page'], 1)
        self.assertEqual(resp.data['page_size'], 10)
        self.assertEqual(resp.data['unread_count'], 2)
        self.assertEqual(len(resp.data['items']), 3)
        item = resp.data['items'][0]
        for field in ('notification_id', 'notification_type', 'content',
                      'target_type', 'target_id', 'is_read', 'created_at'):
            self.assertIn(field, item)

        # unread=true 只过滤 total，unread_count 永远是全量未读数（红点轮询依赖）
        resp = self.get_inbox(unread='true')
        self.assertEqual(resp.data['total'], 2)
        self.assertEqual(resp.data['unread_count'], 2)

    def test_read_single_notification_idempotent_and_idor(self):
        mine = self.seed(self.user_a)[0]
        theirs = self.seed(self.user_b)[0]

        # 他人通知 404（recipient=me 归属条件，IDOR 防线）
        self.auth_as(self.user_b)
        resp = self.client.patch(reverse('notification-read', args=[mine.notification_id]))
        self.assertEqual(resp.status_code, status.HTTP_404_NOT_FOUND)

        self.auth_as(self.user_a)
        resp = self.client.patch(reverse('notification-read', args=[mine.notification_id]))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['unread_count'], 0)
        # 幂等：已读再标仍 200
        resp = self.client.patch(reverse('notification-read', args=[mine.notification_id]))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertTrue(Notification.objects.get(pk=mine.pk).is_read)

    def test_read_all_notifications(self):
        self.seed(self.user_a, 2)
        self.seed(self.user_b)
        self.auth_as(self.user_a)
        resp = self.client.post(reverse('notification-read-all'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['unread_count'], 0)
        self.assertFalse(Notification.objects.filter(recipient=self.user_a, is_read=False).exists())
        # 全部已读只作用于自己，不影响他人
        self.assertTrue(Notification.objects.filter(recipient=self.user_b, is_read=False).exists())

    def test_notification_rolls_back_with_business_transaction(self):
        # push_notification 必须在业务事务内调用：业务失败回滚时通知绝不残留（docs/09 §2）
        with self.assertRaises(RuntimeError):
            with transaction.atomic():
                self.seed(self.user_a)
                raise RuntimeError('业务失败')
        self.assertEqual(Notification.objects.count(), 0)

class OverdueNotificationTests(BorrowAPITestBase):
    """逾期提醒：派生型通知，收件箱查询时惰性生成（docs/09 §5）"""

    def borrow_book(self, due_in_days=7):
        book_id = self.create_book()
        resp = self.borrow(book_id, borrower_name='张三',
                           due_date=(timezone.localdate() + timedelta(days=due_in_days)).isoformat())
        self.assertEqual(resp.status_code, status.HTTP_201_CREATED)
        return BorrowRecord.objects.get(book_id=book_id, return_date__isnull=True)

    def overdue_the_record(self, record, days=3):
        # 直接改模型绕过 API 校验，聚焦逾期派生逻辑
        record.due_date = timezone.localdate() - timedelta(days=days)
        record.save(update_fields=['due_date'])

    def get_inbox(self):
        return self.client.get(reverse('notification-list'))

    def test_overdue_generated_lazily_on_inbox_read(self):
        record = self.borrow_book()
        # 未逾期时收件箱无任何逾期提醒
        self.assertEqual(self.get_inbox().data['total'], 0)
        self.overdue_the_record(record, days=3)
        resp = self.get_inbox()
        self.assertEqual(resp.data['total'], 1)
        notice = Notification.objects.get(recipient=self.user_a)
        self.assertEqual(notice.notification_type, Notification.TYPE_BORROW_OVERDUE)
        self.assertEqual(notice.content, '《三体》借给张三已逾期3天未归还')
        self.assertEqual(notice.target_type, 'borrow_record')
        self.assertEqual(notice.target_id, record.record_id)

    def test_overdue_not_resent_after_read(self):
        # docs/09 §5.3 幂等规则：已读后再次查询不重发（回归 utils.py 幂等修复）
        record = self.borrow_book()
        self.overdue_the_record(record)
        self.get_inbox()
        notice = Notification.objects.get(
            recipient=self.user_a, notification_type=Notification.TYPE_BORROW_OVERDUE)
        notice.is_read = True
        notice.save(update_fields=['is_read'])
        self.get_inbox()
        self.assertEqual(
            Notification.objects.filter(
                recipient=self.user_a,
                notification_type=Notification.TYPE_BORROW_OVERDUE,
            ).count(),
            1,
        )

    def test_due_today_or_future_not_overdue(self):
        # 边界：due_date=今天不算逾期（条件是严格小于今天），未来日期同样不生成
        record = self.borrow_book(due_in_days=0)
        self.get_inbox()
        self.assertEqual(
            Notification.objects.filter(notification_type=Notification.TYPE_BORROW_OVERDUE).count(), 0)
        record.due_date = timezone.localdate() + timedelta(days=5)
        record.save(update_fields=['due_date'])
        self.get_inbox()
        self.assertEqual(
            Notification.objects.filter(notification_type=Notification.TYPE_BORROW_OVERDUE).count(), 0)