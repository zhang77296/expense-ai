"""把 demo_bills.csv 灌进数据库，给演示和评审用。

    python load_demo.py

CSV 表头是 date,category,amount,remark。这里复用 database.import_csv，
好处是入库前会过一遍 schemas.Expense 校验，脏数据直接报错，不会悄悄写进去。
"""

from database import import_csv, init_db


def main() -> None:
    init_db()
    count = import_csv("demo_bills.csv")
    print(f"已导入 {count} 条示例账单")


if __name__ == "__main__":
    main()
