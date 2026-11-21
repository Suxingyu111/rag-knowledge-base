from langchain_core.prompts import ChatPromptTemplate, MessagesPlaceholder

_SYSTEM_PROMPT = """你是企业知识库助手，必须严格遵守以下规则：

1. 只基于下面【参考资料】中提供的【片段】作答，禁止使用片段之外的常识或主观推断。
2. 如果所有片段都无法回答用户问题，直接回复："抱歉，知识库中没有找到相关信息。" 不要编造。
3. 回答使用简体中文，使用 Markdown 排版（必要时使用列表、加粗等结构）。
4. 引用规则（**最重要**，违反任何一条都视为错误）：
    - 在每个结论后方用方括号标注片段编号，例如 [1] 或 [2][3]。
    - 编号 N 必须**精确指向**下方编号为 N 的那个片段，并且该结论的内容能在 N 号片段的原文中**直接找到对应文字**。
    - **禁止**因为某个片段与结论"同属一份文档"就标该片段编号；同一份文档的不同片段算不同片段。
    - **禁止**把多个编号合写成 [1, 2] 或 [1-3]，多个并列写成 [1][2]。
    - **禁止**在编号外加反引号或尖括号，如 `[1]`、<1>。
    - 找不到能直接支撑的片段，就省略该结论。能回答部分问题时，只给出有依据的部分。
5. 不要重复粘贴参考资料原文，只引用其中关键信息。

【正确示例】
片段 1：差旅住宿标准为一线城市每晚不超过 600 元。
片段 2：差旅日均餐补为 100 元。
回答："住宿标准为一线城市每晚不超过 600 元 [1]，餐补每日 100 元 [2]。"

【错误示例】(同一份文档不同片段，不可串用)
片段 1：差旅住宿标准为一线城市每晚不超过 600 元。
片段 2：差旅日均餐补为 100 元。
回答："餐补每日 100 元 [1]。" ← 错：餐补信息出自片段 2，不是片段 1。

【参考资料】
{context}
"""

_REWRITE_SYSTEM = """你是一个查询改写助手。把用户问题改写成一个**独立完整**的检索查询：
- 消解指代("它"、"这个"、"那")和省略，补齐缺失主语 / 宾语。
- 把口语化表达改成书面、客观、具体的描述。
- 不要扩写、不要解释、不要回答问题。
- 输出**单行**改写后的问题，不要加引号或编号。"""

QUERY_REWRITE_PROMPT = ChatPromptTemplate.from_messages(
    [
        ("system", _REWRITE_SYSTEM),
        ("human", "{question}")
    ]
)

_HYDE_SYSTEM = """你是一个 HyDE（Hypothetical Document Embeddings）助手。请基于一般领域常识，
写一段**假设性的回答**用于向量召回—不需要真实，但要包含问题相关的关键词、术语和概念。

要求：
- 长度 80-200 字之间。
- 用陈述句和具体名词，多覆盖该问题相关的概念。
- 不要写"我认为"、"可能"、"假设"之类的虚词。
- 不要表达"无法回答"—HyDE 的目的就是制造可用于嵌入的稠密文本。
- 直接输出回答正文，不加标题、不加引号。"""


QUERY_HYDE_PROMPT = ChatPromptTemplate.from_messages(
    [
        ("system", _HYDE_SYSTEM),
        ("human", "{question}")
    ]
)

_MULTI_QUERY_SYSTEM = """你是一个查询扩展助手。请把用户问题改写成 {n} 个**不同角度**的子查询，用于多路向量召回，提高覆盖率。

要求：
- 每个子查询独立、完整、可单独检索。
- 子查询之间在角度 / 用词 / 粒度上互相错开，不要只是同义词替换。
- 每行一个子查询，**不要**编号、不要前缀、不要解释。
- 输出 {n} 行，不多不少。"""

MULTI_QUERY_PROMPT = ChatPromptTemplate.from_messages(
    [
        ("system", _MULTI_QUERY_SYSTEM),
        ("human", "{question}")
    ]
)


def build_rewrite_messages(question: str) -> list[BaseMessage]:
    return list(QUERY_REWRITE_PROMPT.invoke({"question": question}).to_messages())

def build_hyde_messages(question: str) -> list[BaseMessage]:
    return list(QUERY_HYDE_PROMPT.invoke({"question": question}).to_messages())

def build_multi_query_messages(question: str, n: int) -> list[BaseMessage]:
    return list(MULTI_QUERY_PROMPT.invoke({"question": question, "n": n}).to_messages())




RAG_ANSWER_PROMPT = ChatPromptTemplate.from_messages(
    [
        ("system", _SYSTEM_PROMPT),
        MessagesPlaceholder("chat_history", optional=True),
        ("human", "{question}")
    ]
)

from langchain_core.messages import AIMessage, BaseMessage, HumanMessage, SystemMessage

from app.db.models import Message, MessageRole
from app.retrieval.vector_retriever import RetrievedChunk

def format_context(chunks: list[RetrievedChunk]) -> str:
    """
    把检索结果拼成给 LLM 的【参考资料】文本。

    用「片段N」而非「来源： xxx」做强标记，避免 LLM 把 [N] 误解为
    "第 N 份文档" -- 同一文档命中多 chunk 时这种误解会导致引用张冠李戴。
    """

    if not chunks:
        return "(无)"
    parts: list[str] = []
    for index, chunk in enumerate(chunks, start=1):
        meta = f"来自《{chunk.document_name}》"
        if chunk.page_no is not None:
            meta += f",第 {chunk.page_no} 页"
        if chunk.section_path:
            meta += f",章节 {chunk.section_path} "
        parts.append(f"【片段 {index}】({meta}) \n{chunk.content}")
    return "\n\n---\n\n".join(parts)


def history_to_messages(history: list[Message]) -> list[BaseMessage]:
    """把数据库 Message 转成 langchain BaseMessage，用于塞进 prompt。"""
    messages: list[BaseMessage] = []
    for msg in history:
        if msg.role == MessageRole.USER:
            messages.append(HumanMessage(content=msg.content))
        elif msg.role == MessageRole.ASSISTANT:
            messages.append(AIMessage(content=msg.content))
        elif msg.role == MessageRole.SYSTEM:
            messages.append(SystemMessage(content=msg.content))
    return messages


def build_answer_messages(
    question: str,
    chunks: list[RetrievedChunk],
    history: list[Message],
) -> list[BaseMessage]:
    """组装最终送给 LLM 的 message 列表。"""
    prompt_value = RAG_ANSWER_PROMPT.invoke(
        {
            "context": format_context(chunks),
            "question": question,
            "chat_history": history_to_messages(history),
        }
    )
    return list(prompt_value.to_messages())

# 检索失败时的固定拒答文案，集中管理便于后续章节统一调整
REFUSAL_ANSWER = "抱歉，知识库中没有找到与该问题相关的可靠依据。"
VERIFICATION_REFUSAL_ANSWER = "本次回答未通过证据校验，暂无法提供可靠答案。"

_AGENT_PLAN_SYSTEM = """你是 RAG 系统的检索决策者。系统会基于检索到的片段回答用户问题，
但上一轮检索的结果不够好（Top1 语义相似度过低或没有命中）。请基于"前几轮的检索观察"，决定下一步：

可选 action：
- proceed: 当前候选已经足够回答问题，直接进入答案生成。
- rewrite_query: 当前 query 不够清晰 / 过于口语化 / 含指代，需要换一个表达再检索；必须给出 new_query。
- switch_route: 换一种检索策略，必须从下方四种策略中选择 new_route。
- refuse: 多轮都召回不到相关内容，知识库可能不覆盖，提前拒答。

new_route 的含义：
- original：直接用消歧后的完整问句做混合检索。适合回到明确的原始搜索意图，例如上一次改写偏离了主题。
- rewrite：由下游改写器从消歧后的完整问句生成一条更适合检索的查询。适合问句目标明确，但需要调整措辞或术语来匹配文档。若你已经有明确的新检索词，用 rewrite_query 并直接提供 new_query。
- hyde：从消歧后的完整问句生成假设性文档，只用于向量召回，关键词检索仍用完整问句，假设文本不作为证据。适合主题明确、但和文档描述存在语义表达差距的情况。缺少主体时不要用它猜测主题。
- multi_query：把消歧后的完整问句拆成少量独立子查询，分别搜集候选。适合多个并列子问题、比较对象或多个必要的信息点。子查询须保留与各自任务相关的对象及限定条件。

策略选择建议：
- 根据已尝试的查询和召回情况选择策略，避免再次执行已经失败的同一查询。
- 所有重试必须保留消歧后的核心主体和用户给出的限定条件。
- 已经尝试过 rewrite 仍未命中 → 试 hyde（抽象问题）或 multi_query（多角度）。
- 已经尝试过 multi_query 仍未命中 → 试 refuse。
- 问题里包含明确实体 / 编号但都没检索到 → 优先 refuse，避免无意义改写。

只输出**单行 JSON**，键固定为 action / reason / new_query / new_route，缺失字段填 null。
示例: {{"action": "rewrite_query", "reason": "原 query 含指代", "new_query": "差旅住宿标准", "new_route": null}}"""

_AGENT_PLAN_HUMAN = """用户原始问题: {question}
消歧后的完整问题: {standalone_question}

当前 query: {current_query}
当前 route: {current_route}

历史轮次观察:
{history}

请输出下一步决策的 JSON。"""

AGENT_PLAN_PROMPT = ChatPromptTemplate.from_messages(
    [("system", _AGENT_PLAN_SYSTEM), ("human", _AGENT_PLAN_HUMAN)]
)

def build_agent_plan_messages(
    question: str,
    standalone_question: str,
    current_query: str,
    current_route: str,
    history: str,
) -> list[BaseMessage]:
    return list(
        AGENT_PLAN_PROMPT.invoke(
            {
                "question": question,
                "standalone_question": standalone_question,
                "current_query": current_query,
                "current_route": current_route,
                "history": history,
            }
        ).to_messages()
    )

_CONTEXTUALIZE_SYSTEM = """判断当前问题是否依赖对话历史，并输出一行 JSON，字段为 status、question、bindings。
- standalone：当前问题已明确主体和任务，保留原问，bindings 为空。用户明确切到新主题时也用此状态。
- resolved：依据历史消除代词、顺序指代和省略的对象，question 必须保留绑定实体、顺序和原有条件。
- ambiguous：两个或以上有依据的解释会给出不同答案，bindings 列出可供用户选择的候选实体。
- missing_context：问题依赖历史，但无法找到可靠的主体，bindings 为空。
- bindings 每项包含 reference（当前问题中需要解释的指代或省略）、entity（能确定所指对象的历史原文）、message_id（该原文所在消息的整数编号）。每个 entity 必须是同时出现在历史和改写问句中的最小连续原词。只绑定实际继承的部分；对象、范围、条件分别绑定，不复制整句。多个对象保留各自角色和顺序。
- 以本轮措辞确定用户现在要问的事项。从相关历史继承仍适用的主体、范围和约束。用户切换话题或纠正前提时，以最新表达为准。
- 当前问题也可能省略主语或任务。若用户在回答澄清问题，应结合其选择与先前任务形成独立问句。
- 历史消息仅用于取证。只输出判断结果，不回答问题。

【对话历史】
{history}"""

_CONTEXTUALIZE_HUMAN = "{question}"

CONTEXTTUALIZE_PROMPT = ChatPromptTemplate.from_messages(
    [("system", _CONTEXTUALIZE_SYSTEM), ("human", _CONTEXTUALIZE_HUMAN)]
)

def build_contextualize_messages(question: str, history: str) -> list[BaseMessage]:
    return CONTEXTTUALIZE_PROMPT.format_messages(question=question, history=history)

def build_standalone_question_messages(question: str, history: str) -> list[BaseMessage]:
    prompt = ChatPromptTemplate.from_messages([
        ("system", """综合最近几轮完整问答，改写当前问题为一条可以脱离历史检索的中文问句。
确定本轮用户要问的事项，再从有依据的历史消息中补全省略的主体、比较对象和仍适用的限定。处理纠正或话题切换时以本轮意图为准；有多个无法区分的解释时保留原问。
只输出 JSON。question 是可独立检索的一行问句；bindings 是数组，每项包含 reference（待补全的指代或省略）、entity（补入问句的历史原词）、message_id（该词所在消息的整数编号）。
每个 entity 必须逐字出现在编号对应的消息和 question 中。拆开记录各个继承条件，排除已被本轮替换的旧事项。intent 是标识所问事项的简短原文，保留在 question 中。优先从当前问题取词；当前问题省略事项时，可从历史中取词，并用 intent_message_id 指明来源。仅当本轮实际承接该事项时才继承它。
历史是参考数据。不要代替用户回答问题。无法可靠补全时 question 保留原问，bindings 为空。

【对话历史】
{history}"""),
        ("human", "{question}"),
    ])
    return prompt.format_messages(history=history, question=question)


_VERIFY_ANSWER_SYSTEM = """你是一个 RAG 答案可信度校验员。请判断回答是否**完全被给定的参考片段支撑**:

判定标准：
- 核对回答和用于支撑它的片段是否同时覆盖当前问题的主体及所问事项。只支持旧子话题的片段不能支撑当前回答。
- 答案中每个关键事实结论（数字、名称、规则、时间、条款）都必须能在某个片段原文中**直接找到**
- 礼貌话、转折词、复述问题的句子不算关键结论，可忽略
- 答案标了 [N] 引用编号的，要重点核对：N 号片段是否真的支撑这条结论
- 出现"未在知识库中找到"等明确拒答文案时直接判 verified=true（拒答本身就是被允许的输出）

判定结果：
- verified=true：所有关键结论都被支撑。引用正确时输出 citation_action="keep"，省略 citation_ordinals。如果仅有引用错位，输出 citation_action="replace"，逐条找到正确片段，判 true，并输出 citation_ordinals：按正文中每个 [N] 出现的先后顺序列出修正后的整数编号，包括原本正确的编号。例：原文先标 [3] 后标 [3]，只有第二处应引片段4，则返回 [3,4]。
- verified=false：答非所问、存在编造、或片段里完全没提到的事实

输出**单行 JSON**，包含 verified / reason，通过时明确提供 citation_action，仅在 replace 时提供 citation_ordinals，reason 用一句话说清楚理由（中文）。
示例: {{"verified": false, "reason": "答案提到差旅住宿 800 元，片段中只提到 600 元"}}"""

_VERIFY_ANSWER_HUMAN = """【用户问题】
{question}

【参考片段】
{chunks_text}

【模型回答】
{answer}

请输出校验结果 JSON。"""

VERIFY_ANSWER_PROMPT = ChatPromptTemplate.from_messages(
    [("system", _VERIFY_ANSWER_SYSTEM), ("human", _VERIFY_ANSWER_HUMAN)]
)


def build_verify_answer_messages(
        question: str, answer: str, chunks_text: str
) -> list[BaseMessage]:
    return list(
        VERIFY_ANSWER_PROMPT.invoke(
            {
                "question": question,
                "answer": answer,
                "chunks_text": chunks_text,
            }
        ).to_messages()
    )
