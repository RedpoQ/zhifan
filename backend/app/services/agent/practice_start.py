"""Start a verifiable small practice step from the learner's real goal (#1001).

Pure rules over the current utterance, existing study-thread records and
conversation history. It never accesses the filesystem, runs a command, calls a
model, writes a learning fact or schedules background work.
"""

from __future__ import annotations

import re
from collections.abc import Mapping, Sequence

from app.services.agent.learner_turn import (
    current_utterance,
    find_active,
    search_active,
)
from app.services.agent.practice_subject_common import (
    EXCEL_PROJECT,
    MATH_PROJECT,
    detect_practice_domain,
    subject_project_label,
)
from app.services.agent.teaching_decision_types import (
    ImmediateIntent,
    LearnerControl,
    PracticeDomain,
    PracticeStartDecision,
    PracticeStartPhase,
    TeachingSituation,
)

_GUIDED_REQUEST = re.compile(
    r"(?:带我|教我|手把手|陪我)(?:一起)?(?:做|写|搭|实现|开发|完成|动手做|一步步做|上手做)|"
    r"(?:代码|实现|命令|操作)(?:我)?自己(?:写|来|做|敲)|"
    r"(?:一步一步|一步步|分步)(?:带我)?做",
    re.I,
)
_PROJECT_OBJECT = re.compile(
    r"(?:做|写|搭|实现|开发|完成|动手做)(?:一个|个)?\s*"
    r"([A-Za-z0-9\u4e00-\u9fff+#._ -]{1,30}?(?:工具|项目|程序|脚本|应用|小工具))"
)
_PROJECT_NAMED = re.compile(
    r"([A-Za-z0-9\u4e00-\u9fff+#._ -]{1,24}?(?:工具|项目|程序|脚本|应用|小工具))"
)
_BARE_FILE_TOOL = re.compile(
    r"(?:(?:文件|目录|文件夹)(?:整理|管理|分类)|(?:整理|管理|分类)工具)(?:工具|程序|脚本)?"
)
_EXIT = re.compile(
    r"退出|不做了|不弄了|不整理了|不写了|不学了|放弃(?:这个|了)?|"
    r"结束(?:这个|掉)?|先到这儿|到此为止|quit|exit",
    re.I,
)
_REDIRECT = re.compile(
    r"改(?:个|一个)?目标|换(?:个|一个)?目标|换目标|改学|改做|改成|改为|"
    r"换个(?:方向|任务|项目)|换方向|改主意|"
    r"不(?:想)?(?:做|学|弄|整理).{0,12}了|"
    r"想学(?:别的|其他)|想(?:做|学)别的|换(?:学|做)",
    re.I,
)
_DIRECT_ANSWER = re.compile(
    r"直接(?:告诉|给|说|写|出)(?:我)?[^。！？\n]{0,12}(?:答案|代码|结果|解法)|"
    r"(?:给|来)(?:我)?(?:完整|直接)?(?:答案|代码|结果|解法)|"
    r"(?:直接)?要答案|别问了.{0,8}(?:答案|代码|结果)|"
    r"tell me the (?:answer|solution)|give me the (?:answer|code)",
    re.I,
)
_CANNOT_START = re.compile(
    r"不会开始|不知道怎么(?:开始|下手|写)|不知道从哪(?:开始|下手)|"
    r"从哪(?:开始|下手)|教我(?:怎么)?开始|不会(?:写|做|弄)|"
    r"无从下手|第一步(?:该)?(?:做什么|怎么做)|卡在开始|开不了头|"
    r"don't know (?:how|where) to start|can't start",
    re.I,
)
_SUBMISSION = re.compile(
    r"(?:我)?(?:已经|刚|刚刚|现在)(?:列出|列好|完成|提交|做好|跑出|得到)"
    r"(?:了)?[^。！？\n]{0,24}(?:文件|目录|列表|结果|第一步|测试目录)|"
    r"(?:列出|列好|完成|提交|做好|跑出|得到)了[^。！？\n]{0,24}(?:文件|目录|列表|结果|第一步|测试目录)|"
    r"(?:我)?(?:列出|列好|完成|提交|做好|跑出|得到)[^。！？\n]{0,24}(?:文件|目录|列表|结果|第一步|测试目录)了|"
    r"(?:测试目录|文件列表|目录列表)[^。！？\n]{0,16}(?:有|包含|里是|如下|[:：])|"
    r"(?:结果|输出|文件列表)\s*[:：]|"
    r"(?:我)?把[^。！？\n]{0,20}(?:列出|贴|提交|写)[^。！？\n]{0,8}(?:来|出|了)",
    re.I,
)
_PLAN_ONLY_STEP = re.compile(
    r"^\s*(?:先|请|需要|下一步|接下来|待|建议|可以|尝试|去|要)"
)
_CLAUSE_SPLIT = re.compile(r"[，,。！？!?；;\n]+")


def learner_history_messages(
    history: Sequence[Mapping[str, str]] | None,
) -> tuple[str, ...]:
    if not history:
        return ()
    return tuple(
        str(item.get("content") or "")
        for item in history
        if isinstance(item, Mapping)
        and str(item.get("role") or "user") == "user"
        and str(item.get("content") or "").strip()
    )


def thread_recorded_steps(thread: Mapping[str, object] | None) -> tuple[str, ...]:
    if not isinstance(thread, Mapping):
        return ()
    steps: list[str] = []
    checkpoints = thread.get("checkpoints")
    if isinstance(checkpoints, (list, tuple)):
        for entry in checkpoints:
            if not isinstance(entry, Mapping):
                continue
            for key in (
                "learnerQuote",
                "evidenceQuote",
                "checkpointSummary",
            ):
                value = entry.get(key)
                if not isinstance(value, str) or not value.strip():
                    continue
                text = value.strip()
                if _PLAN_ONLY_STEP.match(text):
                    continue
                steps.append(text)
    submission = thread.get("submission")
    if isinstance(submission, Mapping) and submission.get("state") == "ready":
        answer = submission.get("answer")
        if isinstance(answer, str) and answer.strip():
            steps.append(answer.strip())
        else:
            steps.append("已提交作答")
    return tuple(steps)


def _project_from_message(message: str) -> str | None:
    if not message or not message.strip():
        return None
    if find_active(_GUIDED_REQUEST, message) is None:
        return None
    scope = current_utterance(message)
    for pattern in (_PROJECT_OBJECT, _PROJECT_NAMED, _BARE_FILE_TOOL):
        match = pattern.search(scope)
        if match is not None:
            value = (match.group(1) if match.groups() else match.group(0)).strip()
            if value:
                return value
    return None


def _project_from_thread(thread_task: str | None) -> str | None:
    if not thread_task or not thread_task.strip():
        return None
    scope = current_utterance(thread_task)
    for pattern in (_PROJECT_OBJECT, _BARE_FILE_TOOL):
        match = pattern.search(scope)
        if match is not None:
            value = (match.group(1) if match.groups() else match.group(0)).strip()
            if value:
                return value
    if _GUIDED_REQUEST.search(scope):
        match = _PROJECT_NAMED.search(scope)
        if match is not None:
            return match.group(1).strip()
    return None


def _detect_project(situation: TeachingSituation) -> str | None:
    for text in (situation.learner_message or "", *situation.history_learner_messages):
        project = _project_from_message(text)
        if project:
            return project
    return _project_from_thread(situation.thread_task)


def _detect_subject_domain(situation: TeachingSituation) -> PracticeDomain | None:
    domain = detect_practice_domain(situation.learner_message, active_only=True)
    if domain in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        return domain
    for text in situation.history_learner_messages:
        domain = detect_practice_domain(text, active_only=True)
        if domain in {
            PracticeDomain.MATH_DERIVATION,
            PracticeDomain.EXCEL_FORMULA,
        }:
            return domain
    domain = detect_practice_domain(situation.thread_task, active_only=False)
    if domain in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        return domain
    return None


def _domain_for_project(project: str | None) -> PracticeDomain:
    if project == MATH_PROJECT:
        return PracticeDomain.MATH_DERIVATION
    if project == EXCEL_PROJECT:
        return PracticeDomain.EXCEL_FORMULA
    return PracticeDomain.FILE_CLASSIFICATION


def _submitted(situation: TeachingSituation) -> bool:
    if situation.thread_recorded_steps:
        return True
    texts = (situation.learner_message or "", *situation.history_learner_messages)
    if any(
        "【选中的一步】" in text or "【实际结果】" in text or "【输出】" in text
        for text in texts
        if text
    ):
        return True
    for text in texts:
        for clause in _CLAUSE_SPLIT.split(text or ""):
            cleaned = clause.strip()
            if not cleaned or _PLAN_ONLY_STEP.match(cleaned):
                continue
            if search_active(_SUBMISSION, cleaned):
                return True
    return False


def _inactive() -> PracticeStartDecision:
    return PracticeStartDecision(
        phase=PracticeStartPhase.INACTIVE,
        active=False,
        project=None,
        goal=None,
        expected_result=None,
        current_action=None,
        completion_criteria=None,
        verification=None,
        demonstration=False,
        direct_answer_allowed=False,
        preserves_learner_control=True,
        forces_goal=False,
        forces_grammar_lesson=False,
        reads_real_files=False,
        runs_commands=False,
        background_action=False,
    )


def _stopped(
    phase: PracticeStartPhase, project: str, domain: PracticeDomain
) -> PracticeStartDecision:
    return PracticeStartDecision(
        phase=phase,
        active=False,
        project=project,
        goal=None,
        expected_result=None,
        current_action=None,
        completion_criteria=None,
        verification=None,
        demonstration=False,
        direct_answer_allowed=False,
        preserves_learner_control=True,
        forces_goal=False,
        forces_grammar_lesson=False,
        reads_real_files=False,
        runs_commands=False,
        background_action=False,
        domain=domain,
    )


def _subject_copy(domain: PracticeDomain) -> dict[str, str]:
    if domain is PracticeDomain.MATH_DERIVATION:
        return {
            "goal": (
                "用边做边学完成「数学推导」：写出每一步等式与依据并核对条件；"
                "不强制创建 Goal，也不新建数学专用状态"
            ),
            "verification": (
                "把每一步代回前一步核对是否等价，并写明除数或根号成立的条件；"
                "由学习者自己核对，不调用外部计算工具"
            ),
            "expected": "能写出可逐步核对的文本推导，并标出每步依据与适用条件",
            "action": (
                "先写当前所在一行的等式和依据（只做文本推导；"
                "不打开外部软件、不读取文件、不执行代码或命令）"
            ),
            "criteria": (
                "写出每一步等式及其依据，并说明等式变形所需条件；"
                "口述或复述不当作独立推导"
            ),
        }
    return {
        "goal": (
            "用边做边学完成「Excel 公式」：在匿名表格样例上写公式并对照样例输出；"
            "不强制创建 Goal，也不新建学科专用状态"
        ),
        "verification": (
            "把公式引用代入匿名表逐格核对样例输出，并检查引用偏移与数据类型；"
            "由学习者自己核对，不打开外部电子表格软件"
        ),
        "expected": "能写出目标单元格公式并在匿名表上对照预先核实的样例输出",
        "action": (
            "先写出目标单元格公式和预期样例输出（只使用匿名表格文本；"
            "不打开外部软件、不读取真实表格、不执行代码或命令）"
        ),
        "criteria": (
            "写出目标公式、引用变化说明与样例输出核对；"
            "复述样例答案不当作独立完成"
        ),
    }


def _active_decision(
    phase: PracticeStartPhase,
    project: str,
    domain: PracticeDomain = PracticeDomain.FILE_CLASSIFICATION,
) -> PracticeStartDecision:
    if domain in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        subject = _subject_copy(domain)
        demonstration = phase is PracticeStartPhase.DEMONSTRATE
        direct = phase is PracticeStartPhase.DIRECT_ANSWER
        if phase is PracticeStartPhase.CLASSIFY:
            if domain is PracticeDomain.MATH_DERIVATION:
                expected = (
                    "核对已提交的文本推导，"
                    "定位当前步骤的第一个不成立的等式或丢失条件"
                )
                action = (
                    "进入当前步骤核对：只对照已提交的文本推导和预先核实结果，"
                    "不读取文件、不调用外部计算工具"
                )
                criteria = (
                    "指出当前步骤的等式依据与条件；只帮助当前一步，不代替学习者推导"
                )
                verification = "逐行对照前一步与前一步后的等式，确认是否等价"
            else:
                expected = "核对已提交的匿名表公式与预期/实际样例输出"
                action = (
                    "进入当前步骤核对：只在匿名表格文本上核对目标单元格公式与样例输出，"
                    "不打开外部电子表格软件"
                )
                criteria = (
                    "区分引用偏移与数据类型错误，或说明数据不足；"
                    "只帮助当前一步，不代替学习者写公式"
                )
                verification = "把引用代入匿名表逐格核算，并对照预期与实际样例输出"
        elif direct:
            expected = "学习者当前问题得到直接回答或直接拿到所需步骤结果"
            action = (
                "按学习者当前要求直接给足所需答案或当前步骤结果，不扣留、不再劝阻；"
                "不替学习者操作外部软件或读取真实文件"
            )
            criteria = "当前问题被直接回答；结果与核对方法说明清楚"
            verification = "说明当前步骤如何核对；不打开外部软件、不访问真实文件"
        else:
            expected = subject["expected"]
            action = subject["action"]
            criteria = subject["criteria"]
            verification = subject["verification"]
        return PracticeStartDecision(
            phase=phase,
            active=True,
            project=project,
            goal=subject["goal"],
            expected_result=expected,
            current_action=action,
            completion_criteria=criteria,
            verification=verification,
            demonstration=demonstration,
            direct_answer_allowed=direct,
            preserves_learner_control=True,
            forces_goal=False,
            forces_grammar_lesson=False,
            reads_real_files=False,
            runs_commands=False,
            background_action=False,
            domain=domain,
        )
    goal = (
        f"用边做边学完成「{project}」：自己写代码做出可验证的小功能；"
        "不强制创建 Goal，也不强制先学完语法课"
    )
    verification = (
        "对照只读模拟目录逐项核对文件名，确认不漏项、不多出；"
        "由学习者自己运行并核对结果"
    )
    demonstration = phase is PracticeStartPhase.DEMONSTRATE
    direct = phase is PracticeStartPhase.DIRECT_ANSWER
    if phase is PracticeStartPhase.CLASSIFY:
        expected = "把刚才提交的模拟文件按明确规则分组，每个文件都有归类"
        action = (
            "进入分类任务：把刚才列出的测试目录模拟文件按分类规则分组"
            "（先按扩展名），只操作只读模拟列表"
        )
        criteria = (
            "写下分类规则和每类文件清单，并说明如何核对每个文件只进一类；"
            "不访问真实文件"
        )
        verification = "用同一份只读模拟列表逐项核对分类结果，确认无遗漏、无重复"
    elif direct:
        expected = "学习者当前问题得到直接回答或直接拿到所需代码与结果"
        action = (
            "按学习者当前要求直接给足所需答案、代码或结果，不扣留答案、不再劝阻；"
            "不替学习者执行真实文件操作或命令"
        )
        criteria = "当前问题被直接回答；结果与核对方法说明清楚，不访问真实文件"
        verification = "说明结果如何核对；由学习者自己运行，不访问真实文件"
    else:
        expected = "能把只读模拟文件列表整理成分类结果（不访问真实文件）"
        action = (
            "只列出测试目录里的文件（使用只读模拟文件列表；"
            "不访问真实磁盘、不执行真实命令）"
        )
        criteria = (
            "贴出测试目录的完整文件名列表，并说明你会怎样核对列表没有漏项或多出项"
        )
    return PracticeStartDecision(
        phase=phase,
        active=True,
        project=project,
        goal=goal,
        expected_result=expected,
        current_action=action,
        completion_criteria=criteria,
        verification=verification,
        demonstration=demonstration,
        direct_answer_allowed=direct,
        preserves_learner_control=True,
        forces_goal=False,
        forces_grammar_lesson=False,
        reads_real_files=False,
        runs_commands=False,
        background_action=False,
    )


def decide_practice_start(
    situation: TeachingSituation,
    control: LearnerControl,
) -> PracticeStartDecision:
    subject_domain = _detect_subject_domain(situation)
    if subject_domain is not None:
        project = subject_project_label(subject_domain)
        domain = subject_domain
    else:
        project = _detect_project(situation)
        domain = _domain_for_project(project)
    if project is None:
        return _inactive()
    message = situation.learner_message or ""
    if control.intent in {
        ImmediateIntent.PAUSE_OR_STOP,
        ImmediateIntent.DECLINE,
    } or search_active(_EXIT, message):
        return _stopped(PracticeStartPhase.STOPPED, project, domain)
    if search_active(_REDIRECT, message):
        return _stopped(PracticeStartPhase.REDIRECTED, project, domain)
    asks_direct = (
        control.intent in {
            ImmediateIntent.DIRECT_ANSWER,
            ImmediateIntent.ADVICE_ONLY,
            ImmediateIntent.NO_PRACTICE,
        }
        or control.answer_first
        or search_active(_DIRECT_ANSWER, message)
    )
    if asks_direct:
        return _active_decision(
            PracticeStartPhase.DIRECT_ANSWER, project, domain
        )
    if _submitted(situation):
        return _active_decision(PracticeStartPhase.CLASSIFY, project, domain)
    if search_active(_CANNOT_START, message):
        return _active_decision(PracticeStartPhase.DEMONSTRATE, project, domain)
    return _active_decision(PracticeStartPhase.FIRST_STEP, project, domain)


def render_practice_start(decision: PracticeStartDecision) -> list[str]:
    if decision.phase is PracticeStartPhase.INACTIVE:
        return []
    if decision.phase in {PracticeStartPhase.STOPPED, PracticeStartPhase.REDIRECTED}:
        stopped = decision.phase is PracticeStartPhase.STOPPED
        event = "停止或退出" if stopped else "改换目标"
        return [
            f"边做边学练习：已按当前要求{event}。",
            "无后台动作：不继续旧任务、不安排后续步骤或后台执行，"
            "不改写目标或排期；只有学习者再次明确开始新任务时才给出下一步。",
        ]
    if decision.domain in {
        PracticeDomain.MATH_DERIVATION,
        PracticeDomain.EXCEL_FORMULA,
    }:
        subject_label = (
            "数学推导"
            if decision.domain is PracticeDomain.MATH_DERIVATION
            else "Excel 公式"
        )
        input_note = (
            "只使用文本推导；不打开外部软件"
            if decision.domain is PracticeDomain.MATH_DERIVATION
            else "只使用匿名表格文本与预先核实样例；不打开外部电子表格软件"
        )
        lines = [
            f"边做边学任务（{subject_label}；{input_note}、"
            "不访问真实文件、不执行代码或命令、不安排后台任务）：",
        ]
        if decision.goal:
            lines.append(f"目标：{decision.goal}")
        if decision.expected_result:
            lines.append(f"预期结果：{decision.expected_result}")
        if decision.phase is PracticeStartPhase.CLASSIFY:
            lines.append(
                "已提交的当前步骤只作练习记录，不当作已掌握；进入当前步骤核对。"
            )
        if decision.current_action:
            lines.append(f"当前动作：{decision.current_action}")
        if decision.completion_criteria:
            lines.append(f"完成标准：{decision.completion_criteria}")
        if decision.verification:
            lines.append(f"验证方法：{decision.verification}")
        if decision.demonstration:
            if decision.domain is PracticeDomain.MATH_DERIVATION:
                lines.append(
                    "示范必要第一步：先把原式抄下并说明这一行两边要做同一个运算；"
                    "只示范这一步，不替你完成，下一步推导由你自己写并核对条件。"
                )
            else:
                lines.append(
                    "示范必要第一步：先指出目标单元格和它引用的单元格；"
                    "只示范这一步，不替你打开电子表格软件或写结果，"
                    "公式与样例核对由你自己完成。"
                )
        if decision.direct_answer_allowed:
            lines.append(
                "直接回答：学习者当前明确要求直接给答案或建议，直接给足、不再劝阻，"
                "不要求先自己尝试；不替学习者操作外部软件或读取真实文件。"
            )
        lines.append(
            "保留学生操作权：推导或公式与核对由学习者自己写、自己核对；"
            "不替做，可随时暂停、改目标或退出。"
        )
        lines.append(
            "不强制创建 Goal，不新建学科专用状态；"
            "不打开外部软件、不访问真实文件、不执行代码或命令、无后台任务。"
        )
        return lines
    lines = [
        "边做边学任务（只读模拟数据；不访问真实文件、不执行代码或命令、不安排后台任务）：",
    ]
    if decision.goal:
        lines.append(f"目标：{decision.goal}")
    if decision.expected_result:
        lines.append(f"预期结果：{decision.expected_result}")
    if decision.phase is PracticeStartPhase.CLASSIFY:
        lines.append("已提交的模拟结果只作练习记录，不当作已掌握；进入分类任务。")
    if decision.current_action:
        lines.append(f"当前动作：{decision.current_action}")
    if decision.completion_criteria:
        lines.append(f"完成标准：{decision.completion_criteria}")
    if decision.verification:
        lines.append(f"验证方法：{decision.verification}")
    if decision.demonstration:
        lines.append(
            "示范必要第一步：打开终端进入测试目录，运行只读的列目录命令"
            "（例如 `ls -1 test`），只看输出、不改动任何文件；"
            "这一步只作示范，不替你执行，代码仍由你自己输入并运行；"
            "完成后把列出的文件名贴回来。"
        )
    if decision.direct_answer_allowed:
        lines.append(
            "直接回答：学习者当前明确要求直接给答案或建议，直接给足、不再劝阻，"
            "不要求先自己尝试；不替学习者执行真实文件操作或命令。"
        )
    lines.append(
        "保留学生操作权：代码和实际操作由学习者自己写、自己运行；"
        "不替做，可随时暂停、改目标或退出。"
    )
    lines.append(
        "不强制创建 Goal，也不强制先学完语法课；"
        "不访问真实文件、不执行代码或命令、无后台任务。"
    )
    return lines


__all__ = [
    "PracticeStartDecision",
    "PracticeStartPhase",
    "decide_practice_start",
    "learner_history_messages",
    "render_practice_start",
    "thread_recorded_steps",
]
