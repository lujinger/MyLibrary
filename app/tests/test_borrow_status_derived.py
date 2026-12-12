# D:\project\Python\MyLibrary\app\tests\test_borrow_status_derived.py
from django.db import connection
from django.test.utils import CaptureQueriesContext
from django.urls import reverse
from rest_framework import status

from app.models import Book, BorrowRecord
from app.models.library import Library
from app.tests.test_borrow import BorrowAPITestBase

class BorrowStatusDerivedTests(BorrowAPITestBase):
    """v0.4.0 核心契约：借阅状态不再落库，
    唯一事实源是 BorrowRecord(return_date IS NULL)，
    出参由 with_active_borrow 注解 + SerializerMethodField 派生"""

    def test_new_book_is_available(self):
        """新建图书无任何借阅记录，出参状态为 available"""
        book_id = self.create_book()
        resp = self.client.get(reverse('book-detail', args=[book_id]))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['borrow_status'], 'available')

    def test_borrow_derives_borrowed(self):
        """借出生成未归还记录，出参派生为 borrowed"""
        book_id = self.create_book()
        self.borrow(book_id)
        self.assertTrue(BorrowRecord.objects.filter(
            book_id=book_id, return_date__isnull=True).exists())
        resp = self.client.get(reverse('book-detail', args=[book_id]))
        self.assertEqual(resp.data['borrow_status'], 'borrowed')

    def test_return_derives_available(self):
        """归还后无未归还记录，出参恢复 available"""
        book_id = self.create_book()
        record_id = self.borrow(book_id).data['record_id']
        self.return_book(record_id)
        resp = self.client.get(reverse('book-detail', args=[book_id]))
        self.assertEqual(resp.data['borrow_status'], 'available')

    def test_direct_record_without_field_sync_still_borrowed(self):
        """绕过接口直接造一条未归还记录（不写任何状态字段），
        出参仍为 borrowed——证明状态完全由记录派生，不存在字段漂移"""
        book_id = self.create_book()
        BorrowRecord.objects.create(book_id=book_id, borrower_name='直造记录')
        resp = self.client.get(reverse('book-detail', args=[book_id]))
        self.assertEqual(resp.data['borrow_status'], 'borrowed')

    def test_list_borrow_status_no_n_plus_one(self):
        """列表 borrow_status 来自一次 Exists 注解：图书数量增加，查询数不变"""
        self.create_book()
        with CaptureQueriesContext(connection) as before:
            resp = self.client.get(reverse('book-list'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)

        default_library = Library.objects.get(owner=self.user_a, is_default=True)
        Book.objects.bulk_create([
            Book(book_name=f'批量书{i}', author='佚名',
                 owner=self.user_a, library=default_library)
            for i in range(10)
        ])
        with CaptureQueriesContext(connection) as after:
            resp = self.client.get(reverse('book-list'), {'page_size': 50})
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        # 1 本 -> 11 本，前后查询数一致：派生不随行数产生额外查询（零 N+1）
        self.assertEqual(len(before.captured_queries), len(after.captured_queries))
        self.assertEqual(len(resp.data['items']), 11)
        for item in resp.data['items']:
            self.assertIn(item['borrow_status'], ('available', 'borrowed'))

    def test_patch_borrow_status_silently_ignored(self):
        """borrow_status 只读：PATCH 传入被忽略，返回 200 且状态不变"""
        book_id = self.create_book()
        resp = self.client.patch(
            reverse('book-detail', args=[book_id]),
            {'borrow_status': 'lost'}, format='json')
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['borrow_status'], 'available')

    def test_stats_borrowed_matches_active_records(self):
        """/stats 的 book_borrowed 与派生规则一致：等于未归还记录数"""
        b1 = self.create_book('三体')
        self.create_book('活着')
        self.borrow(b1)
        resp = self.client.get(reverse('stats-overview'))
        self.assertEqual(resp.status_code, status.HTTP_200_OK)
        self.assertEqual(resp.data['book_total'], 2)
        self.assertEqual(resp.data['book_borrowed'], 1)

    def test_double_borrow_still_400(self):
        """重复借出：派生复查拦截，返回 400 且不产生第二条未归还记录"""
        book_id = self.create_book()
        self.borrow(book_id)
        resp = self.borrow(book_id)
        self.assertEqual(resp.status_code, status.HTTP_400_BAD_REQUEST)
        self.assertEqual(BorrowRecord.objects.filter(
            book_id=book_id, return_date__isnull=True).count(), 1)