from category_service import CATEGORIES
from query_parser import answer_question

def answer_from_params(params):
    period = params.get("period")
    category = params.get("category")
    metric = params.get("metric")

    if period not in ("今天", "昨天", "这个月", "上个月"):
        return "请补充要查询的时间，例如这个月。"

    if metric == "支出合计":
        if category not in CATEGORIES:
            return "请指定要查询的类别，例如餐饮或交通。"
        if period in ("今天", "昨天") and category != "餐饮":
            return "按天查询目前支持餐饮，其他类别可以按月查询。"
        return answer_question(f"{period}{category}花了多少")

    if metric in ("分类占比", "最高消费类别"):
        if period != "这个月" or category is not None:
            return "目前支持查询本月所有类别的占比和最高消费类别。"
        if metric == "分类占比":
            return answer_question("这个月各类支出占比是多少")
        return answer_question("这个月哪类花得最多")

    return "请说明要查支出金额、分类占比，还是最高消费类别。"


if __name__ == "__main__":
    examples = [
        {"period": "这个月", "category": "交通", "metric": "支出合计"},
        {"period": "这个月", "category": None, "metric": "分类占比"},
        {"period": "这个月", "category": None, "metric": "最高消费类别"},
    ]
    for params in examples:
        print(answer_from_params(params))