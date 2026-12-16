"""P0-C1 (#805): deterministic dual-view teaching decision contract.

Every clause of stage C is asserted on the structured decision, then on the
rendered prompt block, so the contract is a behaviour owner rather than prompt
prose. The three named teaching cases (DNS introduction, League of Legends
analogy for cache expiry, Wiki-style exploration) have their own cases.
"""

from __future__ import annotations

from dataclasses import replace

import pytest

from app.models.hint_state import (
    HINT_STATE_NOT_RECORDED,
    HINT_STATE_SHOWN,
    HINT_STATE_UNKNOWN,
)
from app.services.agent.prompt import (
    SECTION_TEACHING_DECISION,
    build_system_prompt,
    build_teaching_contract,
    render_context_sections,
    render_prompt,
)
from app.services.agent.teaching import correction_approach_for
from app.services.agent.teaching_decision import (
    BLOCKAGE_MINIMAL_QUESTION,
    CURRENT_EXPLICIT_EVIDENCE_PRIORITY,
    DIRECTION_MINIMAL_QUESTION,
    HISTORY_CLUE_ROLE,
    INTERVENTIONS,
    INTERVENTION_LABELS,
    SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT,
    AttemptFact,
    BlockageCause,
    BlockageEvidence,
    DepthLevel,
    EvidenceFact,
    GoalFact,
    HypothesisFact,
    ImmediateIntent,
    Intervention,
    Perspective,
    PrerequisiteFact,
    PriorKnowledgeFact,
    TeachingSituation,
    decide_from_learning_context,
    decide_teaching,
    render_teaching_decision,
)


def _wrong_attempts(count: int, *, same_question: bool = False) -> tuple[AttemptFact, ...]:
    return tuple(
        AttemptFact(
            attempt_id=f"attempt-{index}",
            question_id="q-1" if same_question else f"q-{index}",
            thread_id="thread-1",
            result="wrong",
            occurred_at=f"2026-01-01T00:0{index}:00+00:00",
        )
        for index in range(count)
    )


def test_perspectives_stay_parallel_with_and_without_local_binding() -> None:
    local = decide_teaching(
        TeachingSituation(
            thread_task="讲清 DNS 解析流程",
            material_topic="DNS 入门",
            lesson_topic="DNS",
        )
    )
    global_only = decide_teaching(
        TeachingSituation(goals=(GoalFact("部署网站", "2026-12-31"),))
    )

    for decision in (local, global_only):
        assert decision.perspectives == (
            Perspective.GLOBAL_NAVIGATION,
            Perspective.CONTEXTUAL_COACHING,
        )
        assert decision.to_dict()["perspectives"] == [
            "global_navigation",
            "contextual_coaching",
        ]
        assert decision.direction.next_step
    assert local.local_guidance.task == "讲清 DNS 解析流程"
    assert local.focus == Perspective.CONTEXTUAL_COACHING.value
    assert global_only.focus == Perspective.GLOBAL_NAVIGATION.value


def test_unclear_direction_offers_step_basis_uncertainty_and_one_question() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="我现在该先学什么？",
            asks_for_direction=True,
        )
    )

    assert decision.direction.state == "unclear"
    assert decision.direction.next_step
    assert decision.direction.basis
    assert decision.direction.uncertainty
    assert decision.question == DIRECTION_MINIMAL_QUESTION
    assert decision.question_about == "direction"
    assert decision.forced_goal_creation is False
    assert decision.forced_assessment is False
    assert decision.forced_task_tree is False
    assert decision.forced_setup == ()
    rendered = render_teaching_decision(decision)
    assert rendered.count("只问这一个问题") == 1
    assert "不强制建档" not in rendered


def test_direction_uses_deadline_and_current_practice_as_basis() -> None:
    decision = decide_teaching(
        TeachingSituation(
            goals=(
                GoalFact("准备期末", "2026-12-31"),
                GoalFact("先修实验", "2026-01-15"),
            ),
            current_practice=("完成 DNS 小测",),
        )
    )

    assert decision.direction.state == "clear"
    assert "先修实验" in decision.direction.next_step
    assert "2026-01-15" in decision.direction.next_step
    assert any("完成 DNS 小测" in item for item in decision.direction.basis)


def test_only_one_question_survives_competing_direction_and_blockage() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="我下一步该学什么？我又卡住了",
            asks_for_direction=True,
            attempts=_wrong_attempts(2),
        )
    )

    assert decision.question == BLOCKAGE_MINIMAL_QUESTION
    assert decision.question_about == "blockage"
    assert decision.direction.question is None
    rendered = render_teaching_decision(decision)
    assert rendered.count("只问这一个问题") == 1


@pytest.mark.parametrize(
    ("message", "intent", "primary", "read_only", "answer_first", "hints_allowed"),
    [
        (
            "别解释了，直接告诉我答案。",
            ImmediateIntent.DIRECT_ANSWER,
            Intervention.EXPLANATION,
            False,
            True,
            False,
        ),
        (
            "先让我自己尝试，暂时不要提示。",
            ImmediateIntent.SELF_ATTEMPT_FIRST,
            Intervention.INDEPENDENT_ATTEMPT,
            False,
            False,
            False,
        ),
        (
            "一步一步带我做。",
            ImmediateIntent.STEP_BY_STEP,
            Intervention.DEMONSTRATION,
            False,
            False,
            True,
        ),
        (
            "只要建议，别出题。",
            ImmediateIntent.ADVICE_ONLY,
            Intervention.EXPLANATION,
            True,
            True,
            False,
        ),
        (
            "我不做题，只讲讲。",
            ImmediateIntent.NO_PRACTICE,
            Intervention.EXPLANATION,
            True,
            False,
            True,
        ),
        (
            "先暂停一下。",
            ImmediateIntent.PAUSE_OR_STOP,
            Intervention.NO_INTERVENTION,
            True,
            False,
            False,
        ),
        (
            "我不想学了。",
            ImmediateIntent.DECLINE,
            Intervention.NO_INTERVENTION,
            True,
            False,
            False,
        ),
    ],
)
def test_immediate_intent_overrides_default_teaching_stance(
    message: str,
    intent: ImmediateIntent,
    primary: Intervention,
    read_only: bool,
    answer_first: bool,
    hints_allowed: bool,
) -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message=message,
            goals=(GoalFact("部署网站", "2026-12-31"),),
            lesson_topic="DNS",
            unread_range="第 2–4 段",
        )
    )

    assert decision.control.intent is intent
    assert decision.intervention.intervention is primary
    assert decision.control.read_only is read_only
    assert decision.control.answer_first is answer_first
    assert decision.control.hints_allowed is hints_allowed
    assert decision.question is None
    if read_only or intent is ImmediateIntent.DIRECT_ANSWER:
        assert decision.control.practice_allowed is False
        assert Intervention.INDEPENDENT_ATTEMPT not in decision.intervention.allowed
        assert Intervention.HINT not in decision.intervention.allowed
    rendered = render_teaching_decision(decision)
    if read_only:
        assert "本轮只读" in rendered
    if answer_first:
        assert "先直接给出答案或建议" in rendered


def test_intervention_catalogue_has_the_closed_seven_choices() -> None:
    assert tuple(item.value for item in INTERVENTIONS) == (
        "contrast",
        "demonstration",
        "explanation",
        "visualization",
        "hint",
        "independent_attempt",
        "no_intervention",
    )
    assert set(INTERVENTION_LABELS) == set(INTERVENTIONS)
    decision = decide_teaching(TeachingSituation(lesson_topic="DNS"))
    assert set(decision.intervention.allowed) <= set(INTERVENTIONS)


def test_analogy_uses_prior_game_experience_and_states_its_boundary() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="可以用我熟悉的英雄联盟经验来类比缓存时效吗？",
            lesson_topic="缓存时效",
            prior_knowledge=(
                PriorKnowledgeFact(
                    domain="英雄联盟",
                    familiar_concept="技能冷却与版本更新",
                    target_concept="缓存时效",
                    shared_property="时间窗口与过期",
                    non_transferable=("英雄补丁", "胜负条件"),
                ),
            ),
        )
    )

    analogy = decision.personalization.analogy
    assert analogy is not None
    assert analogy.domain == "英雄联盟"
    assert analogy.target_concept == "缓存时效"
    assert "类比只对应" in analogy.boundary
    assert "英雄联盟" in analogy.boundary
    assert "不适用于真实系统" in analogy.boundary
    assert "英雄补丁" in analogy.boundary
    assert "胜负条件" in analogy.boundary
    rendered = render_teaching_decision(decision)
    assert "个性化类比" in rendered
    assert "类比边界" in rendered


def test_analogy_is_not_forced_when_it_does_not_match_the_topic() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="讲讲 DNS 解析。",
            lesson_topic="DNS 解析",
            prior_knowledge=(
                PriorKnowledgeFact(
                    domain="英雄联盟",
                    familiar_concept="技能冷却",
                    target_concept="缓存时效",
                ),
            ),
        )
    )
    assert decision.personalization.analogy is None


def test_dns_introduction_controls_depth_by_prerequisite() -> None:
    unknown = TeachingSituation(
        learner_message="部署网站要学 DNS，先讲什么？我想直接深入 TCP/UDP。",
        goals=(GoalFact("部署网站", "2026-12-31"),),
        lesson_topic="DNS",
        material_topic="DNS 入门",
        prerequisites=(PrerequisiteFact("域名与 IP 的关系", "unknown"),),
        desired_depth=DepthLevel.ADVANCED.value,
        advanced_topics=("TCP/UDP",),
    )
    foundation = decide_teaching(unknown).personalization.prerequisite_depth
    assert foundation.depth is DepthLevel.FOUNDATION
    assert foundation.missing_or_unknown == ("域名与 IP 的关系",)
    assert foundation.deferred_topics == ("TCP/UDP",)
    assert "域名与 IP 的关系" in foundation.reason
    foundation_text = render_teaching_decision(decide_teaching(unknown))
    assert "先补基础" in foundation_text
    assert "暂缓深入：TCP/UDP" in foundation_text

    known = replace(
        unknown,
        prerequisites=(PrerequisiteFact("域名与 IP 的关系", "known"),),
    )
    advanced = decide_teaching(known).personalization.prerequisite_depth
    assert advanced.depth is DepthLevel.ADVANCED
    assert advanced.deferred_topics == ()
    assert "TCP/UDP" in advanced.reason


def test_wiki_style_exploration_keeps_the_return_cue_to_mainline() -> None:
    decision = decide_teaching(
        TeachingSituation(
            learner_message="我想顺着兴趣探索 Linux，之后再回到 DNS。",
            thread_task="部署网站时 DNS 怎么工作",
            lesson_topic="DNS",
            mainline="部署网站时 DNS 怎么工作",
        )
    )

    interest = decision.personalization.interest
    assert interest is not None
    assert "Linux" in interest.exploring
    assert interest.mainline == "部署网站时 DNS 怎么工作"
    assert "返回主线" in interest.return_cue
    assert "DNS" in interest.return_cue
    assert decision.local_guidance.task == "部署网站时 DNS 怎么工作"
    assert decision.forced_goal_creation is False
    assert decision.forced_task_tree is False
    rendered = render_teaching_decision(decision)
    assert "兴趣探索：Linux" in rendered
    assert "返回主线" in rendered


@pytest.mark.parametrize(
    ("evidence", "cause", "primary"),
    [
        (
            BlockageEvidence(problem_statement_unclear=True, learner_blocked=True),
            BlockageCause.PROBLEM_STATEMENT,
            Intervention.CONTRAST,
        ),
        (
            BlockageEvidence(prerequisite_gap=True, learner_blocked=True),
            BlockageCause.PREREQUISITE_KNOWLEDGE,
            Intervention.DEMONSTRATION,
        ),
        (
            BlockageEvidence(understanding_gap=True, learner_blocked=True),
            BlockageCause.UNDERSTANDING,
            Intervention.EXPLANATION,
        ),
        (
            BlockageEvidence(execution_slip=True, learner_blocked=True),
            BlockageCause.EXECUTION,
            Intervention.HINT,
        ),
    ],
)
def test_repeated_blockage_distinguishes_four_causes(
    evidence: BlockageEvidence,
    cause: BlockageCause,
    primary: Intervention,
) -> None:
    decision = decide_teaching(
        TeachingSituation(
            blockage_evidence=evidence,
            attempts=_wrong_attempts(2),
        )
    )

    assert decision.performance.blockage.reviewed is True
    assert decision.performance.blockage.cause is cause
    assert decision.performance.blockage.single_question is None
    assert decision.intervention.intervention is primary
    assert decision.question is None
    rendered = render_teaching_decision(decision)
    assert "受阻复核" in rendered


def test_same_thread_consecutive_wrong_is_not_same_concept_wrong() -> None:
    decision = decide_teaching(
        TeachingSituation(attempts=_wrong_attempts(3))
    )
    performance = decision.performance

    assert performance.consecutive_wrong == 3
    assert performance.wrong_scope == "same_thread"
    assert performance.concept_attribution == "unknown"
    assert (
        performance.concept_attribution_reason
        == SAME_THREAD_WRONG_IS_NOT_SAME_CONCEPT
    )
    assert performance.mastery_claimed is False
    assert performance.single_correct_is_mastery is False
    assert performance.blockage.reviewed is True
    assert performance.blockage.cause is None
    assert performance.blockage.minimal_distinguisher == "single_question"
    assert decision.question == BLOCKAGE_MINIMAL_QUESTION
    rendered = render_teaching_decision(decision)
    assert "范围：same_thread" in rendered
    assert "概念归因：unknown" in rendered


def test_same_question_repeat_is_scoped_differently_from_same_thread() -> None:
    decision = decide_teaching(
        TeachingSituation(attempts=_wrong_attempts(2, same_question=True))
    )
    assert decision.performance.wrong_scope == "same_question"
    assert decision.performance.concept_attribution == "unknown"


def test_one_correct_answer_is_not_mastery_and_hint_states_stay_distinct() -> None:
    correct = decide_teaching(
        TeachingSituation(
            attempts=(
                AttemptFact(
                    attempt_id="ok-1",
                    question_id="q-1",
                    thread_id="thread-1",
                    result="correct",
                    hint_state=HINT_STATE_SHOWN,
                ),
            )
        )
    )
    performance = correct.performance
    assert performance.consecutive_wrong == 0
    assert performance.mastery_claimed is False
    assert performance.single_correct_is_mastery is False
    assert performance.independence_claimed is False
    assert performance.hint_states == (HINT_STATE_SHOWN,)
    assert performance.hint_limit == "hint_shown_before_answer"

    unknown = decide_teaching(
        TeachingSituation(
            attempts=(
                AttemptFact(
                    attempt_id="ok-2",
                    result="correct",
                    hint_state=HINT_STATE_UNKNOWN,
                ),
            )
        )
    )
    assert unknown.performance.hint_states == (HINT_STATE_UNKNOWN,)
    assert unknown.performance.hint_limit == "hint_state_unknown"

    recorded = decide_teaching(
        TeachingSituation(
            attempts=(
                AttemptFact(
                    attempt_id="ok-3",
                    result="correct",
                    hint_state=HINT_STATE_NOT_RECORDED,
                ),
            )
        )
    )
    assert recorded.performance.hint_limit == "in_app_record_only_not_independence_proof"


def test_new_evidence_revises_old_hypothesis_and_history_stays_a_clue() -> None:
    decision = decide_teaching(
        TeachingSituation(
            previous_hypothesis=HypothesisFact("缺少前置知识", key="prereq"),
            current_evidence=(
                EvidenceFact(
                    summary="学习者独立答对了前置题",
                    source="current_explicit",
                    stance="contradicts",
                    key="prereq",
                ),
            ),
            history_clues=("旧记录显示前置知识缺失",),
        )
    )
    performance = decision.performance
    assert performance.evidence_priority == CURRENT_EXPLICIT_EVIDENCE_PRIORITY
    assert performance.revision is not None
    assert performance.revision.previous_hypothesis == "缺少前置知识"
    assert "独立答对了前置题" in performance.revision.revised_explanation
    assert performance.revision.history_role == HISTORY_CLUE_ROLE
    rendered = render_teaching_decision(decision)
    assert "修正解释" in rendered
    assert "已按当前明确证据更正为" in rendered
    assert "独立答对了前置题" in rendered
    assert "不再成立" not in rendered
    assert "历史只作线索" in rendered


def test_history_clue_alone_never_revises_a_hypothesis() -> None:
    decision = decide_teaching(
        TeachingSituation(
            previous_hypothesis=HypothesisFact("缺少前置知识"),
            current_evidence=(
                EvidenceFact(
                    summary="旧线索说不会",
                    source="history_clue",
                    stance="contradicts",
                ),
            ),
            history_clues=("旧线索说不会",),
        )
    )
    assert decision.performance.revision is None
    assert decision.performance.evidence_priority == CURRENT_EXPLICIT_EVIDENCE_PRIORITY


def test_global_decision_does_not_extend_fixed_count_correction_rule() -> None:
    assert correction_approach_for(1) == "direct"
    assert correction_approach_for(2) == "contrast"
    assert correction_approach_for(3) == "counterexample"

    evidence = BlockageEvidence(understanding_gap=True, learner_blocked=True)
    two = decide_teaching(
        TeachingSituation(
            attempts=_wrong_attempts(2),
            blockage_evidence=evidence,
        )
    )
    five = decide_teaching(
        TeachingSituation(
            attempts=_wrong_attempts(5),
            blockage_evidence=evidence,
        )
    )
    assert two.performance.consecutive_wrong == 2
    assert five.performance.consecutive_wrong == 5
    assert two.intervention.intervention is Intervention.EXPLANATION
    assert five.intervention.intervention is Intervention.EXPLANATION
    assert "correction_approach" not in two.to_dict()


def test_prompt_renders_owner_decision_and_keeps_prefix_byte_constant() -> None:
    context = {
        "goal": {"name": "部署网站", "deadline": "2026-12-31"},
        "material": {
            "unitTitle": "DNS 入门",
            "excerpt": "域名通过 DNS 解析到 IP。",
            "segmentIndex": 1,
            "segmentCount": 3,
            "nextSegment": 2,
        },
        "thread": {"title": "部署网站", "problemStatement": "DNS 怎么工作"},
        "learningState": {
            "observed": {
                "recentAttempts": {
                    "items": [
                        {
                            "attemptId": "attempt-1",
                            "questionId": "q-1",
                            "threadId": "thread-1",
                            "result": "wrong",
                            "hintState": {"state": "shown"},
                            "occurredAt": "2026-01-01T00:02:00+00:00",
                        },
                        {
                            "attemptId": "attempt-2",
                            "questionId": "q-2",
                            "threadId": "thread-1",
                            "result": "wrong",
                            "hintState": {"state": "unknown"},
                            "occurredAt": "2026-01-01T00:01:00+00:00",
                        },
                    ]
                }
            }
        },
    }
    direct = render_prompt(
        user_input="直接告诉我答案。", learning_context=context
    )
    attempt_first = render_prompt(
        user_input="先让我自己尝试，暂时不要提示。", learning_context=context
    )

    assert SECTION_TEACHING_DECISION in direct
    assert SECTION_TEACHING_DECISION in attempt_first
    assert "本轮先直接给出答案或建议" in direct
    assert "本轮干预：独立尝试" in attempt_first
    assert "未读范围：第 2–3 段" in direct
    assert "范围：same_thread" in direct
    assert "部署网站" in direct
    assert SECTION_TEACHING_DECISION not in render_context_sections(context)
    assert SECTION_TEACHING_DECISION not in build_teaching_contract()
    assert SECTION_TEACHING_DECISION not in build_system_prompt()
    assert render_prompt(
        user_input="直接告诉我答案。", learning_context=context
    ) == direct


def test_decide_from_learning_context_is_deterministic_and_matches_render() -> None:
    context = {
        "goal": {"name": "准备网络期中", "deadline": "2026-12-20"},
        "learningState": {
            "user_reported": {
                "goals": {
                    "items": [
                        {"name": "准备网络期中", "deadline": "2026-12-20"},
                        {"name": "完成实验", "deadline": None},
                    ]
                }
            },
            "observed": {
                "recentAttempts": {
                    "items": [
                        {
                            "attemptId": "a-1",
                            "questionId": "q-1",
                            "threadId": "t-1",
                            "result": "wrong",
                            "hintState": {"state": "not_recorded"},
                        }
                    ]
                },
                "threads": {
                    "items": [{"title": "5.2", "nextAction": "继续 5.2"}]
                },
            },
        },
    }
    first = decide_from_learning_context(context, learner_message="下一步学什么？")
    second = decide_from_learning_context(context, learner_message="下一步学什么？")
    assert first.to_dict() == second.to_dict()
    assert first.direction.next_step
    assert first.local_guidance.task is None
    assert first.personalization.prerequisite_depth.depth is DepthLevel.TARGETED
    assert render_teaching_decision(first) == render_teaching_decision(second)
