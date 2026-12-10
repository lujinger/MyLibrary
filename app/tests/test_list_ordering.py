from django.urls import reverse
from rest_framework import status

from app.models.book import Book
from app.tests.test_books import BookAPITestBase
from app.tests.test_borrow import BorrowAPITestBase

class BookOrderingTests(BookAPITestBase):
    """GET /book 排序白名单 + 稳定分页键 + permission 组合筛选"""

    def setUp(self):
        super().setUp()
        # 建 3 本书，书名各异便于断言排序
        self.create_book(book_name='C书', author='作者C')
        self.create_book(book_name='A书', author='作者A')
        self.create_book(book_name='B书', author='作者B')

    def _names(self, resp):
        return [item['book_name'] for item in resp.data['items']]

    def test_ordering_book_name_asc(self):
        resp = self.client.get(reverse('book-list'), {'ordering': 'book_name'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self._names(resp), ['A书', 'B书', 'C书'])

    def test_ordering_book_name_desc(self):
        resp = self.client.get(reverse('book-list'), {'ordering': '-book_name'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self._names(resp), ['C书', 'B书', 'A书'])

    def test_ordering_view_count_desc(self):
        # 直接 ORM 设置 view_count（API 只读）
        books = {b.book_name: b for b in Book.objects.filter(owner=self.user_a)}
        Book.objects.filter(pk=books['A书'].pk).update(view_count=10)
        Book.objects.filter(pk=books['B书'].pk).update(view_count=5)
        resp = self.client.get(reverse('book-list'), {'ordering': '-view_count'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self._names(resp), ['A书', 'B书', 'C书'])

    def test_ordering_invalid_returns_400(self):
        resp = self.client.get(reverse('book-list'), {'ordering': 'id; DROP TABLE'})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('ordering', resp.data['detail'])

    def test_ordering_empty_uses_default(self):
        # 不传 ordering 走默认 -created_at，行为不变（仅多了 book_id tiebreaker）
        resp = self.client.get(reverse('book-list'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 3)

class BookPermissionFilterTests(BookAPITestBase):
    """GET /book permission 组合筛选"""

    def setUp(self):
        super().setUp()
        self.create_book(book_name='公开书', permission='public')
        self.create_book(book_name='私密书', permission='private')
        self.create_book(book_name='好友书', permission='friends_only')

    def _names(self, resp):
        return {item['book_name'] for item in resp.data['items']}

    def test_filter_public(self):
        resp = self.client.get(reverse('book-list'), {'permission': 'public'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(self._names(resp), {'公开书'})

    def test_filter_private(self):
        resp = self.client.get(reverse('book-list'), {'permission': 'private'})
        self.assertEqual(resp.data['total'], 1)
        self.assertEqual(self._names(resp), {'私密书'})

    def test_filter_friends_only(self):
        resp = self.client.get(reverse('book-list'), {'permission': 'friends_only'})
        self.assertEqual(resp.data['total'], 1)
        self.assertEqual(self._names(resp), {'好友书'})

    def test_filter_combined_with_keyword(self):
        resp = self.client.get(reverse('book-list'), {'permission': 'public', 'keyword': '公开'})
        self.assertEqual(resp.data['total'], 1)

    def test_filter_invalid_returns_400(self):
        resp = self.client.get(reverse('book-list'), {'permission': 'everyone'})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)

    def test_filter_ignored_when_scope_public(self):
        # scope=public 时传 permission 应被忽略（不报错），返回他人的 public 书
        self.auth_as(self.user_b)
        resp = self.client.get(reverse('book-list'), {'scope': 'public', 'permission': 'private'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # alice 的 public 书对 bob 可见
        self.assertIn('公开书', self._names(resp))
        # private/好友书不可见
        self.assertNotIn('私密书', self._names(resp))

class BorrowOrderingTests(BorrowAPITestBase):
    """GET /borrow 排序白名单"""

    def setUp(self):
        super().setUp()
        self.b1 = self.create_book(book_name='书甲')
        self.b2 = self.create_book(book_name='书乙')
        self.borrow(self.b1)
        self.borrow(self.b2)

    def test_ordering_invalid_returns_400(self):
        resp = self.client.get(reverse('borrow-list'), {'ordering': 'evil'})
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertIn('ordering', resp.data['detail'])

    def test_ordering_borrow_date_asc(self):
        resp = self.client.get(reverse('borrow-list'), {'ordering': 'borrow_date'})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 2)

    def test_ordering_empty_uses_default(self):
        resp = self.client.get(reverse('borrow-list'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['total'], 2)