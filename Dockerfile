# 一个镜像两用：compose 里 api 跑 uvicorn，web 跑 streamlit
FROM python:3.11-slim

ENV PYTHONDONTWRITEBYTECODE=1 \
    PYTHONUNBUFFERED=1 \
    PIP_NO_CACHE_DIR=1

WORKDIR /app

# 依赖单独一层，改代码时不用重新装包
COPY requirements.txt .
RUN pip install -r requirements.txt -i https://pypi.tuna.tsinghua.edu.cn/simple

COPY . .

# SQLite 放到挂载卷里，容器删了数据还在
ENV EXPENSE_DB_PATH=/data/expense.db
VOLUME ["/data"]

EXPOSE 8000 8501

CMD ["uvicorn", "main:app", "--host", "0.0.0.0", "--port", "8000"]
