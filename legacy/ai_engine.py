import os

def get_ai_response(query, context_logs):
    """
    处理 AI 问答逻辑。
    如果配置了 OPENAI_API_KEY，则调用真实大模型；否则返回基于规则的模拟回复。
    """
    api_key = os.getenv("OPENAI_API_KEY")

    # 构建上下文文本
    context_text = "\n".join([
        f"日期: {log['date']} | 状态: {log['type']} | 项目: {log.get('project', '无')} | 事项: {log['title']}"
        for log in context_logs
    ])

    prompt = f"""
    你是一个专业的工作效率助手。以下是用户最近的工作记录：
    {context_text}

    用户的问题是：{query}
    请根据上述记录，用简洁、专业的语气回答用户的问题，并给出建议。
    """

    if api_key:
        try:
            from openai import OpenAI
            client = OpenAI(api_key=api_key)
            response = client.chat.completions.create(
                model="gpt-3.5-turbo",
                messages=[
                    {"role": "system", "content": "你是一个专业的工作效率助手。"},
                    {"role": "user", "content": prompt}
                ]
            )
            return response.choices[0].message.content
        except Exception as e:
            return f"调用 AI 接口时出错: {str(e)}"
    else:
        # 模拟回复 (未配置 API Key 时)
        done_count = sum(1 for log in context_logs if log['type'] == 'done')
        todo_count = sum(1 for log in context_logs if log['type'] == 'todo')

        return f"""
        *(当前为模拟 AI 回复。如需接入真实大模型，请在环境变量中设置 `OPENAI_API_KEY`)*

        根据你提供的数据，我为你进行了初步分析：
        1. **进度概览**：在最近的记录中，你完成了 **{done_count}** 项任务，还有 **{todo_count}** 项待办。
        2. **针对你的问题**：“{query}”
           - 从数据来看，你的工作节奏保持得不错。
           - 建议：请优先处理高优先级的 `blocked` 或 `todo` 事项。

        需要我为你生成一份详细的周报草稿吗？
        """