def get_css():
    return """
    <style>
    /* 隐藏 Streamlit 默认的页眉和页脚，让界面更像独立 APP */
    header[data-testid="stHeader"] {
        background: rgba(0,0,0,0);
    }
    footer {visibility: hidden;}

    /* =========================================
       全局背景：科技拉丝感与动态渐变
       ========================================= */
    .stApp {
        /* 浅色模式背景 */
        background:
            radial-gradient(circle at 10% 20%, rgba(56, 189, 248, 0.05) 0%, transparent 40%),
            radial-gradient(circle at 90% 80%, rgba(168, 85, 247, 0.05) 0%, transparent 40%),
            linear-gradient(135deg, #f8fafc 0%, #e2e8f0 100%);
        background-attachment: fixed;
    }

    /* 暗色模式背景自动切换 */
    @media (prefers-color-scheme: dark) {
        .stApp {
            background:
                radial-gradient(circle at 10% 20%, rgba(56, 189, 248, 0.15) 0%, transparent 40%),
                radial-gradient(circle at 90% 80%, rgba(168, 85, 247, 0.15) 0%, transparent 40%),
                linear-gradient(135deg, #0f172a 0%, #020617 100%);
        }
    }

    /* =========================================
       核心组件：透明玻璃卡片 (Glassmorphism)
       ========================================= */
    .glass-card {
        background: rgba(255, 255, 255, 0.4);
        backdrop-filter: blur(16px) saturate(180%);
        -webkit-backdrop-filter: blur(16px) saturate(180%);
        border: 1px solid rgba(255, 255, 255, 0.6);
        border-radius: 20px;
        box-shadow:
            0 8px 32px 0 rgba(31, 38, 135, 0.1),
            inset 0 1px 0 0 rgba(255, 255, 255, 0.5); /* 顶部高光，增加立体感 */
        padding: 2rem;
        margin-bottom: 1.5rem;
        transition: all 0.3s cubic-bezier(0.25, 0.8, 0.25, 1);
        position: relative;
        overflow: hidden;
    }

    /* 玻璃卡片悬停效果 */
    .glass-card:hover {
        transform: translateY(-4px);
        box-shadow:
            0 12px 40px 0 rgba(31, 38, 135, 0.15),
            inset 0 1px 0 0 rgba(255, 255, 255, 0.6);
        border-color: rgba(56, 189, 248, 0.5); /* 科技蓝边框 */
    }

    /* 暗色模式下的玻璃卡片 */
    @media (prefers-color-scheme: dark) {
        .glass-card {
            background: rgba(30, 41, 59, 0.5);
            border: 1px solid rgba(255, 255, 255, 0.08);
            box-shadow:
                0 8px 32px 0 rgba(0, 0, 0, 0.3),
                inset 0 1px 0 0 rgba(255, 255, 255, 0.05);
        }
        .glass-card:hover {
            border-color: rgba(56, 189, 248, 0.4);
        }
    }

    /* =========================================
       表单与输入框美化
       ========================================= */
    .stTextInput > div > div > input,
    .stTextArea > div > div > textarea,
    .stSelectbox > div > div {
        background: rgba(255, 255, 255, 0.2) !important;
        border: 1px solid rgba(255, 255, 255, 0.3) !important;
        backdrop-filter: blur(5px);
        border-radius: 12px !important;
        color: inherit !important;
    }

    @media (prefers-color-scheme: dark) {
        .stTextInput > div > div > input,
        .stTextArea > div > div > textarea,
        .stSelectbox > div > div {
            background: rgba(15, 23, 42, 0.4) !important;
            border: 1px solid rgba(255, 255, 255, 0.1) !important;
        }
    }

    /* 按钮美化 */
    .stButton > button {
        background: linear-gradient(135deg, rgba(56, 189, 248, 0.8), rgba(168, 85, 247, 0.8));
        color: white !important;
        border: none !important;
        border-radius: 12px !important;
        font-weight: 600;
        backdrop-filter: blur(10px);
        box-shadow: 0 4px 15px rgba(56, 189, 248, 0.3);
        transition: all 0.2s ease;
    }
    .stButton > button:hover {
        transform: scale(1.02);
        box-shadow: 0 6px 20px rgba(56, 189, 248, 0.5);
    }

    /* 聊天输入框美化 */
    .stChatInput > div {
        background: rgba(255, 255, 255, 0.3) !important;
        border-radius: 20px !important;
        border: 1px solid rgba(255, 255, 255, 0.4) !important;
        backdrop-filter: blur(10px);
    }
    </style>
    """