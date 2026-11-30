import streamlit as st
import requests
import pandas as pd

st.set_page_config(page_title="AI 智能记账助手", page_icon="💰")
st.title("💰 AI 智能记账助手")
st.write("恭喜！前端已成功连接后端真实数据库。")

# 队长的后端地址
BACKEND_URL = "http://127.0.0.1:8000"

# --- 区域 1：图表展示 ---
st.subheader("📊 消费统计图表")

try:
    # 请求真实接口
    response = requests.get(f"{BACKEND_URL}/expenses")
    if response.status_code == 200:
        # 提取返回的 JSON 数据
        data = response.json()
        # 根据你的截图，数据被包裹在 "data" 字段里
        records = data.get("data", [])
        
        if records:
            df = pd.DataFrame(records)
            # 展示表格
            st.dataframe(df)
            # 画柱状图
            if 'category' in df.columns and 'amount' in df.columns:
                st.bar_chart(df, x="category", y="amount")
        else:
            st.info("数据库里暂时没有账单哦。")
    else:
        st.error(f"获取数据失败，状态码：{response.status_code}")
except Exception as e:
    st.error(f"连接后端失败，请确保黑框框里的 uvicorn 还在运行！错误信息：{e}")

st.divider()

# --- 区域 2：自然语言查账 ---
st.subheader("🗣️ 自然语言查账")
user_query = st.text_input("试试问：这个月吃饭花了多少？")

if st.button("发送提问"):
    if user_query:
        with st.spinner("AI 正在思考..."):
            try:
                # 请求查账接口（假设参数名是 question）
                query_response = requests.post(
                    f"{BACKEND_URL}/query/ask", 
                    json={"question": user_query} 
                )
                if query_response.status_code == 200:
                    st.success("AI 回答：")
                    st.write(query_response.json())
                else:
                    st.error("提问失败，请检查接口参数。")
            except Exception as e:
                st.error(f"请求出错：{e}")