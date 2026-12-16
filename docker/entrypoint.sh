#!/bin/sh
set -e

# 收集静态文件（DEBUG=False 时 admin 与 drf-spectacular 的静态资源依赖它）
python manage.py collectstatic --noinput

# 应用迁移（幂等，已迁移的会跳过）
python manage.py migrate --noinput

# 执行 CMD 传入的命令（gunicorn ...）
exec "$@"