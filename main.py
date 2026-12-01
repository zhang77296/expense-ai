from fastapi import FastAPI, HTTPException
from pydantic import BaseModel
from query_parser import answer_question
import database
from schemas import Expense
from upload import router as ocr_router

app = FastAPI(title="记账AI")
app.include_router(ocr_router)
# 起服务时保证表结构存在，评审第一次访问就不会 500
database.init_db()



import os
from dotenv import load_dotenv

load_dotenv()


@app.get("/health")
def health():
    return {"msg":"服务正常，访问 /docs 看接口"}

class RecordItem(BaseModel):
    amount: float
    date: str
    category: str
    merchant: str | None = None
    note: str | None = None

@app.post("/expenses")
def add_expense(item: RecordItem):
    payload = {
        "amount": item.amount,
        "category": item.category,
        "date": item.date,
        "merchant": item.merchant or "",
        "note": item.note or "",
        "source": "text",
    }
    try:
        expense = Expense(**payload)
    except Exception as exc:
        raise HTTPException(status_code=422, detail=f"字段校验没通过：{exc}")
    new_id = database.create_expense(expense.model_dump())
    return {"ok": True, "id": new_id, "data": expense.model_dump()}


class ParseReq(BaseModel):
    text: str


@app.post("/record/parse")
def parse_record(req: ParseReq):
    """一句话记账：文本进，结构化草稿出。只解析不入库，等用户确认再走 /expenses。"""
    from llm_parser import parse_text

    result = parse_text(req.text)
    if "error" in result:
        raise HTTPException(status_code=422, detail=result["error"])
    return result


@app.get("/expenses")
def get_expenses(month: str | None = None):
    """不传 month 返回全部账单，传了只返回该月。

    原来这里自己 sqlite3.connect("expense.db")，既绕过了 database.py，
    也不认 EXPENSE_DB_PATH，容器里数据库路径一换就读不到。
    """
    if month:
        rows = database.list_expenses(f"{month}-01", f"{month}-31")
    else:
        rows = database.list_expenses("0000-01-01", "9999-12-31")
    return {"data": rows}

class BudgetReq(BaseModel):
    category: str
    monthly_limit: float
    month: str | None = None


def _this_month() -> str:
    from datetime import date

    return date.today().strftime("%Y-%m")


@app.post("/budget")
def set_budget(req: BudgetReq):
    """设置某月某类别预算，已存在就覆盖。"""
    month = req.month or _this_month()
    database.upsert_budget(req.category, req.monthly_limit, month)
    return {"ok": True, "status": database.budget_status(req.category, month)}


@app.get("/budget")
def get_budget(category: str = "", month: str | None = None):
    """不传 category 就返回当月总花费，传了就返回预算使用情况。"""
    month = month or _this_month()
    if not category:
        spent = database.sum_expenses(f"{month}-01", f"{month}-31")
        return {"month": month, "category": "全部", "spent": spent}
    return {"status": database.budget_status(category, month)}

class AskReq(BaseModel):
    question: str

@app.post("/query/ask")
async def ask_question(req: AskReq):
    try:
        result = answer_question(req.question)
        return {"reply": result}
    except Exception as e:
        return {"reply": f"暂时无法处理该查询，错误：{str(e)}"}

if __name__ == "__main__":
    import uvicorn
    uvicorn.run("main:app", host="127.0.0.1", port=8000, reload=True)
