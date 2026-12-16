# 多阶段不必：本项目无前端构建，单层即可。依赖层先拷 requirements 利用缓存。
FROM python:3.11-slim

# Python 不写 .pyc、输出不缓冲；pip 不缓存、不提示版本
ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1 \
    PIP_DISABLE_PIP_VERSION_CHECK=1

WORKDIR /app

# 1) 先装依赖：requirements 不变时这层命中缓存，加速构建
COPY requirements.txt ./
RUN pip install --no-cache-dir -r requirements.txt

# 2) 拷项目代码（.dockerignore 已排除 .venv / db.sqlite3 / .env / __pycache__）
COPY . .

RUN chmod +x docker/entrypoint.sh

EXPOSE 8000

# entrypoint 负责 collectstatic + migrate，再 exec 启动 gunicorn
ENTRYPOINT ["docker/entrypoint.sh"]
CMD ["gunicorn", "MyLibrary.wsgi:application", \
     "--bind", "0.0.0.0:8000", \
     "--workers", "3", \
     "--timeout", "60"]