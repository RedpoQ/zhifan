"""Optional structured follow-up question card format for coach turns."""
from __future__ import annotations

FOLLOW_UP_CARD_CONTRACT = (
    "需要向学员提出诊断、澄清或苏格拉底追问"
    "（且学员未要求直接讲解、讲完即停、暂停或不做题）时，"
    "可在正文末尾附一个闭合的 ```zhifan-questions JSON 代码块供前端渲染为分步作答卡，"
    "讲解、答案和反馈仍写在正文中：\n"
    '{"questions":[{"id":"q1","prompt":"问题","kind":"single|multi|text",'
    '"options":[{"key":"A","label":"选项"}],"allowReason":true,"placeholder":"可选提示"}]}'
    "\n最多 3 题；single/multi 至少 2 个选项。"
)
