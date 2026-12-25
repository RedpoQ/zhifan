/**
 * 模型动作的预算表 —— 由后端登记表生成，不要手改。
 *
 * 所有者：`backend/app/services/model_budget.py`。生成命令：
 *   backend/.venv/bin/python backend/scripts/generate_model_budgets.py
 * 陈旧会被 `backend/tests/test_model_budget_declaration.py` 判红。
 *
 * 每个动作只声明一次超时与尝试次数；前端的请求窗口由这张表推导
 * （`@/lib/request-timeouts`），不再各写一份数字（#527）。
 */
export const MODEL_ACTION_BUDGETS = {
  explainer: { timeoutSeconds: 120, attempts: 2 },
  question_generation: { timeoutSeconds: 120, attempts: 2 },
  practice_pack: { timeoutSeconds: 120, attempts: 2 },
  challenge_prompt: { timeoutSeconds: 30, attempts: 1 },
  response_commentary: { timeoutSeconds: 30, attempts: 1 },
  ai_learning_tasks: { timeoutSeconds: 30, attempts: 1 },
  document_answer: { timeoutSeconds: 30, attempts: 1 },
  chat_probe: { timeoutSeconds: 15, attempts: 1 },
} as const

export type ModelAction = keyof typeof MODEL_ACTION_BUDGETS
