# 性能压测脚本：模拟真实用户链路（注册 → 登录 → 列书/建书/查通知/查统计）
# 运行（先起服务再压）：
#   locust -f scripts/locustfile.py --host http://127.0.0.1:8000 \
#     --headless -u 50 -r 10 -t 2m --html locust-report.html --csv locust-report
import uuid

from locust import HttpUser, task, between

class MyLibraryUser(HttpUser):
    """模拟一个真实用户：启动时注册登录，之后反复执行业务请求。"""

    wait_time = between(0.5, 1.5)  # 模拟真实用户两次操作间的思考间隔

    def on_start(self):
        # 每个虚拟用户用唯一用户名，避免注册撞名
        suffix = uuid.uuid4().hex[:8]
        self.username = f"loadtest_{suffix}"
        self.password = "Test123456!"

        with self.client.post(
            "/api/user/register",
            json={"username": self.username, "password": self.password},
            catch_response=True,
            name="POST /api/user/register",
        ) as resp:
            if resp.status_code not in (201, 400):
                resp.failure(f"register failed: {resp.status_code}")
                return

        with self.client.post(
            "/api/user/login",
            json={"username": self.username, "password": self.password},
            catch_response=True,
            name="POST /api/user/login",
        ) as resp:
            if resp.status_code != 200:
                resp.failure(f"login failed: {resp.status_code}")
                return
            self.token = resp.json().get("access_token")

        self.headers = {"Authorization": f"Bearer {self.token}"}

    # 权重：数字越大被选中概率越高，模拟真实用户的操作分布
    @task(3)
    def list_books(self):
        self.client.get("/api/book?page=1&page_size=10", headers=self.headers,
                        name="GET /api/book")

    @task(0)
    def create_book(self):
        with self.client.post(
            "/api/book",
            json={"book_name": f"压测书{uuid.uuid4().hex[:4]}", "author": "压测作者"},
            headers=self.headers,
            catch_response=True,
            name="POST /api/book",
        ) as resp:
            if resp.status_code not in (200, 201):
                resp.failure(f"create book failed: {resp.status_code}")

    @task(2)
    def list_notifications(self):
        self.client.get("/api/notification?page=1&page_size=10", headers=self.headers,
                        name="GET /api/notification")

    @task(1)
    def get_me(self):
        self.client.get("/api/user/me", headers=self.headers, name="GET /api/user/me")

    @task(1)
    def get_stats(self):
        self.client.get("/api/stats/overview", headers=self.headers,
                        name="GET /api/stats/overview")