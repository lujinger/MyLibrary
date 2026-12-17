#!/usr/bin/env bash
set -e

# Render 构建阶段：装依赖 → 收集静态 → 跑迁移
# 迁移放在构建里：保证服务启动时 schema 已就绪，探活不撞未迁移的表
python -m pip install --upgrade pip
pip install -r requirements.txt
python manage.py collectstatic --noinput
python manage.py migrate --noinput