import streamlit as st
from datetime import date
import database as db
import styles
import ai_engine

# ==========================================
# 1. 页面基础配置与初始化
# ==========================================
st.set_page_config(
    page_title="WorkLog AI",
    page_icon="✨",
    layout="wide",
    initial_sidebar_state="expanded"
)

# 注入自定义 CSS (玻璃质感与光暗主题)
st.markdown(styles.get_css(), unsafe_allow_html=True)

# 初始化数据库
db.init_db()

# ==========================================
# 2. 侧边栏导航
# ==========================================
with st.sidebar:
    st.markdown('<div class="glass-card">', unsafe_allow_html=True)
    st.markdown("### ✨ WorkLog AI")
    st.caption("本地优先 · 智能工作流")

    page = st.radio(
        "导航",
        ["📝 工作记录", "🤖 AI 助手"],
        label_visibility="collapsed"
    )
    st.divider()
    st.markdown("**系统状态**")
    st.success("🟢 数据库已连接")
    st.markdown('</div>', unsafe_allow_html=True)

# ==========================================
# 3. 主页面路由
# ==========================================

if page == "📝 工作记录":
    st.title("📝 今日工作流")

    col1, col2 = st.columns([1.5, 1])

    # 左侧：今日概览
    with col1:
        st.markdown('<div class="glass-card">', unsafe_allow_html=True)
        st.subheader("📅 今日概览")

        logs = db.get_today_logs()
        if not logs:
            st.info("今天还没有记录，在右侧开始你的第一条记录吧！")
        else:
            icon_map = {'done': '✅', 'doing': '🔄', 'todo': '📌', 'blocked': '⛔', 'note': '📝'}
            for log in logs:
                icon = icon_map.get(log['type'], '•')
                st.markdown(f"#### {icon} {log['title']}")
                if log['project']:
                    st.caption(f"📁 项目: {log['project']}")
                if log['detail']:
                    st.markdown(f"> {log['detail']}")
                st.divider()

        st.markdown('</div>', unsafe_allow_html=True)

    # 右侧：快速记录表单
    with col2:
        st.markdown('<div class="glass-card">', unsafe_allow_html=True)
        st.subheader("✍️ 快速记录")

        with st.form("add_log_form", clear_on_submit=True):
            title = st.text_input("事项标题 *", placeholder="例如：完成 API 接口设计")
            p_type = st.selectbox("状态类型", ["done", "doing", "todo", "blocked", "note"])
            project = st.text_input("所属项目", placeholder="可选")
            detail = st.text_area("详细描述/备注", height=120, placeholder="可选")

            submit = st.form_submit_button("💾 保存记录", use_container_width=True)

            if submit:
                if not title:
                    st.error("标题不能为空！")
                else:
                    db.add_log(title, p_type, detail, project)
                    st.success("✅ 记录已保存！")
                    st.rerun() # 刷新页面以显示新记录

        st.markdown('</div>', unsafe_allow_html=True)

elif page == "🤖 AI 助手":
    st.title("🤖 智能数据分析")

    st.markdown('<div class="glass-card">', unsafe_allow_html=True)
    st.subheader("💬 与你的工作数据对话")
    st.caption("AI 将基于你的历史工作记录回答你的问题。")

    # 获取上下文数据
    context_logs = db.get_recent_logs(limit=50)

    # 初始化聊天历史
    if "messages" not in st.session_state:
        st.session_state.messages = [
            {"role": "assistant", "content": "你好！我是你的工作助手。你可以问我：'我这周完成了哪些核心工作？' 或 '帮我总结一下最近的阻塞点'。"}
        ]

    # 显示聊天历史
    for message in st.session_state.messages:
        with st.chat_message(message["role"]):
            st.markdown(message["content"])

    # 处理用户输入
    if prompt := st.chat_input("问我关于工作的任何问题..."):
        st.session_state.messages.append({"role": "user", "content": prompt})
        with st.chat_message("user"):
            st.markdown(prompt)

        with st.chat_message("assistant"):
            with st.spinner("正在分析你的工作数据..."):
                response = ai_engine.get_ai_response(prompt, context_logs)
            st.markdown(response)

        st.session_state.messages.append({"role": "assistant", "content": response})

    st.markdown('</div>', unsafe_allow_html=True)