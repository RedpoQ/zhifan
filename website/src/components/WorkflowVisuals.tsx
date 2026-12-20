import { useId, useState, type KeyboardEvent } from "react";
import { ArrowRight, RotateCcw } from "lucide-react";

export type StepKey = "organize" | "understand" | "train" | "review";

const ORGANIZE_NODES = [
  {
    id: "n1",
    code: "01",
    title: "地址空间",
    status: "已有观察",
    tone: "var(--verified)",
    detail: "已有一次无提示闭卷作答记录 · 为「TLB 与页表」提供前置寻址概念。",
  },
  {
    id: "n2",
    code: "02",
    title: "TLB 与页表",
    status: "前置概念 · 已读",
    tone: "var(--ink-secondary)",
    detail: "前置依赖：01 地址空间 · 已读原文，可随时发起回忆检验。",
  },
  {
    id: "n3",
    code: "03",
    title: "缺页异常处理",
    status: "学到这里 · 3 条摘录",
    tone: "var(--primary)",
    detail: "当前停靠单元 · 已关联 3 条原文摘录与 1 条改写笔记。",
  },
  {
    id: "n4",
    code: "04",
    title: "页面置换与脏页",
    status: "待复查",
    tone: "var(--accent)",
    detail: "上次试答漏掉修改位（Dirty Bit）写回判断 · 已排入今日复习。",
  },
] as const;

export function WorkflowVisual({
  step,
  onStepChange,
  highlightFromTrain = false,
  revised = false,
  onRevisedChange,
}: {
  step: StepKey;
  onStepChange?: (next: StepKey, fromTrain?: boolean) => void;
  highlightFromTrain?: boolean;
  revised?: boolean;
  onRevisedChange?: (next: boolean) => void;
}) {
  const uid = useId();
  const [selectedNode, setSelectedNode] = useState<string>("n3");
  const [localRevised, setLocalRevised] = useState(false);

  const isRevised = onRevisedChange ? revised : localRevised;
  const setRevised = (next: boolean) => {
    if (onRevisedChange) {
      onRevisedChange(next);
    } else {
      setLocalRevised(next);
    }
  };

  const handleNodeKey = (event: KeyboardEvent<SVGGElement>, id: string) => {
    if (event.key === "Enter" || event.key === " ") {
      event.preventDefault();
      setSelectedNode(id);
    }
  };

  const activeNode = ORGANIZE_NODES.find((n) => n.id === selectedNode) ?? ORGANIZE_NODES[2];
  const wfArrowId = `${uid}-wf-arrow`;
  const wfArrowPrimaryId = `${uid}-wf-arrow-primary`;
  const cfArrowId = `${uid}-cf-arrow`;
  const cfLoopId = `${uid}-cf-loop`;

  if (step === "organize") {
    return (
      <div className="flex flex-col gap-region">
        <div className="flex flex-wrap items-baseline justify-between gap-x-region gap-y-tight text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            知识结构图 · <span className="whitespace-nowrap">虚拟内存</span>
          </span>
          <span style={{ color: "var(--ink-muted)" }}>点击或回车查看单元状态</span>
        </div>

        {/* Interactive SVG Knowledge Dependency Graph (flat tinted surface, full keyboard & ARIA support) */}
        <div
          className="hidden sm:block rounded-[12px] p-region"
          style={{ backgroundColor: "var(--surface-subtle)" }}
        >
          <svg
            viewBox="0 0 560 156"
            className="w-full h-auto block"
            aria-label="虚拟内存章节前置依赖结构图"
          >
            <defs>
              <marker id={wfArrowId} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
              <marker id={wfArrowPrimaryId} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--primary)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
            </defs>

            {/* Edges */}
            <path d="M126 52 H174" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd={`url(#${wfArrowId})`} />
            <path d="M312 52 H360" stroke="var(--primary)" strokeWidth="1.6" markerEnd={`url(#${wfArrowPrimaryId})`} />
            <path d="M243 80 V116 H360" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeDasharray="4 4" markerEnd={`url(#${wfArrowId})`} />

            {/* Node 1 */}
            <g
              className="wf-node cursor-pointer"
              role="button"
              tabIndex={0}
              aria-pressed={selectedNode === "n1"}
              aria-label="01 地址空间：已有观察"
              onClick={() => setSelectedNode("n1")}
              onKeyDown={(event) => handleNodeKey(event, "n1")}
            >
              <rect
                x="8"
                y="24"
                width="118"
                height="56"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n1" ? "var(--primary)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n1" ? "2" : "1.2"}
              />
              <text x="18" y="46" fill="var(--ink)" fontSize="13" fontWeight="600">01 地址空间</text>
              <text x="18" y="66" fill="var(--verified)" fontSize="13">已有观察</text>
            </g>

            {/* Node 2 */}
            <g
              className="wf-node cursor-pointer"
              role="button"
              tabIndex={0}
              aria-pressed={selectedNode === "n2"}
              aria-label="02 TLB 与页表：前置概念已读"
              onClick={() => setSelectedNode("n2")}
              onKeyDown={(event) => handleNodeKey(event, "n2")}
            >
              <rect
                x="178"
                y="24"
                width="134"
                height="56"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n2" ? "var(--primary)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n2" ? "2" : "1.2"}
              />
              <text x="190" y="46" fill="var(--ink)" fontSize="13" fontWeight="600">02 TLB 与页表</text>
              <text x="190" y="66" fill="var(--ink-secondary)" fontSize="13">前置 · 已读</text>
            </g>

            {/* Node 3 */}
            <g
              className="wf-node cursor-pointer"
              role="button"
              tabIndex={0}
              aria-pressed={selectedNode === "n3"}
              aria-label="03 缺页异常处理：学到这里，3 条摘录"
              onClick={() => setSelectedNode("n3")}
              onKeyDown={(event) => handleNodeKey(event, "n3")}
            >
              <rect
                x="364"
                y="24"
                width="188"
                height="56"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n3" ? "var(--primary)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n3" ? "2" : "1.2"}
              />
              <circle cx="378" cy="42" r="3.5" fill="var(--primary)" />
              <text x="388" y="46" fill="var(--ink)" fontSize="13" fontWeight="700">03 缺页异常处理</text>
              <text x="378" y="66" fill="var(--primary)" fontSize="13" fontWeight="500">学到这里 · 3 摘录</text>
            </g>

            {/* Node 4 */}
            <g
              className="wf-node cursor-pointer"
              role="button"
              tabIndex={0}
              aria-pressed={selectedNode === "n4"}
              aria-label="04 页面置换与脏页：待复查"
              onClick={() => setSelectedNode("n4")}
              onKeyDown={(event) => handleNodeKey(event, "n4")}
            >
              <rect
                x="364"
                y="92"
                width="188"
                height="48"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n4" ? "var(--accent)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n4" ? "2" : "1.2"}
              />
              <circle cx="378" cy="116" r="3.5" fill="var(--accent)" />
              <text x="388" y="120" fill="var(--ink)" fontSize="13" fontWeight="600">04 页面置换</text>
              <text x="502" y="120" fill="var(--accent)" fontSize="13" fontWeight="500">待复查</text>
            </g>
          </svg>
        </div>

        <ol className="sm:hidden m-0 p-0 list-none space-y-inline text-[14px]">
          {ORGANIZE_NODES.map((node) => {
            const active = node.id === selectedNode;
            return (
              <li key={node.id}>
                <button
                  type="button"
                  aria-pressed={active}
                  onClick={() => setSelectedNode(node.id)}
                  className="w-full min-h-[44px] flex flex-wrap items-baseline justify-between gap-x-stack rounded-[10px] border p-stack text-left cursor-pointer"
                  style={{
                    borderColor: active ? "var(--primary)" : "var(--border)",
                    backgroundColor: active ? "var(--surface-subtle)" : "var(--surface)",
                  }}
                >
                  <strong style={{ color: "var(--ink)" }}>
                    {node.code}　{node.title}
                  </strong>
                  <span style={{ color: node.tone }}>{node.status}</span>
                </button>
              </li>
            );
          })}
        </ol>

        <div className="flex items-center justify-between gap-region text-[14px]" style={{ color: "var(--ink-secondary)" }}>
          <span>{activeNode.detail}</span>
          <span className="shrink-0 font-medium" style={{ color: "var(--verified)" }}>
            本机阅读
          </span>
        </div>
      </div>
    );
  }

  if (step === "understand") {
    return (
      <div className="flex flex-col gap-region">
        <div className="flex flex-wrap items-baseline justify-between gap-x-region gap-y-tight text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            概念流程图 · 缺页如何恢复现场
          </span>
          <span style={{ color: "var(--ink-muted)" }}>原文第 3 节 · 互动图解示意</span>
        </div>

        {/* Visual Concept Flow Diagram */}
        <div
          className="hidden sm:block rounded-[12px] p-region"
          style={{ backgroundColor: "var(--surface-subtle)" }}
        >
          <svg
            viewBox="0 0 560 124"
            className="w-full h-auto block"
            role="img"
            aria-label="缺页异常处理与指令重执行概念流程图"
          >
            <defs>
              <marker id={cfArrowId} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
              <marker id={cfLoopId} viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--primary)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
            </defs>

            <rect x="6" y="16" width="106" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="59" y="42" textAnchor="middle" fill="var(--ink)" fontSize="13" fontWeight="600">访问虚拟地址</text>

            <path d="M112 38 H142" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd={`url(#${cfArrowId})`} />

            <rect x="146" y="16" width="122" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="207" y="42" textAnchor="middle" fill="var(--ink)" fontSize="13" fontWeight="600">有效位 = 0 缺页</text>

            <path d="M268 38 H298" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd={`url(#${cfArrowId})`} />

            <rect x="302" y="16" width="116" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="360" y="42" textAnchor="middle" fill="var(--ink)" fontSize="13" fontWeight="600">内核换入页面</text>

            <path d="M418 38 H448" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd={`url(#${cfArrowId})`} />

            <rect x="452" y="16" width="102" height="44" rx="9" fill="var(--surface)" stroke="var(--primary)" strokeWidth="1.6" />
            <text x="503" y="42" textAnchor="middle" fill="var(--primary)" fontSize="13" fontWeight="700">更新页表</text>

            {/* Feedback return loop */}
            <path
              d="M503 60 V96 H59 V64"
              fill="none"
              stroke="var(--primary)"
              strokeWidth="1.5"
              strokeDasharray="5 4"
              markerEnd={`url(#${cfLoopId})`}
            />
            <rect x="190" y="83" width="186" height="26" rx="6" fill="var(--surface)" stroke="var(--border)" strokeWidth="1" />
            <text x="283" y="100" textAnchor="middle" fill="var(--primary)" fontSize="13" fontWeight="600">
              返回并重执行原指令
            </text>
          </svg>
        </div>

        <ol className="sm:hidden list-decimal list-inside space-y-inline rounded-[12px] bg-[var(--surface-subtle)] p-region text-[14px]">
          <li>访问虚拟地址，发现页面不在内存</li>
          <li>内核将页面调入内存</li>
          <li>更新页表</li>
          <li className="font-semibold" style={{ color: "var(--primary)" }}>返回并重新执行原指令</li>
        </ol>

        {/* Paired confirmed personal note (flat divider instead of nested bordered card) */}
        <div className="pt-region border-t" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center justify-between gap-stack text-[14px] mb-tight">
            <span className="font-semibold" style={{ color: "var(--verified)" }}>
              我确认的笔记
            </span>
            <span style={{ color: "var(--ink-muted)" }}>用自己的话复述</span>
          </div>
          <p className="m-0 text-[14px]" style={{ color: "var(--ink-secondary)" }}>
            刚才那条指令还没执行完。把页面调入内存后，要重新执行它，才能完成这次访问。
          </p>
        </div>
      </div>
    );
  }

  if (step === "train") {
    return (
      <div className="flex flex-col gap-region">
        <div className="flex flex-wrap items-baseline justify-between gap-x-region gap-y-tight text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            变式简答题 · 原文已遮蔽
          </span>
          <span style={{ color: "var(--ink-muted)" }}>无提示作答</span>
        </div>

        <div
          className="rounded-[12px] p-region flex flex-col gap-stack"
          style={{ backgroundColor: "var(--surface-subtle)" }}
        >
          <p className="m-0 text-[15px] font-medium" style={{ color: "var(--ink)" }}>
            题目：当物理内存已没有空闲页框时，缺页处理流程会多出哪两个关键判断？
          </p>
          <p className="m-0 pt-stack border-t text-[14px]" style={{ borderColor: "var(--border)", color: "var(--ink-secondary)" }}>
            {isRevised ? (
              <>
                补全后作答：先通过 LRU 算法选中淘汰页，再<strong style={{ color: "var(--ink)" }}>检查其修改位（Dirty Bit），若已修改则先写回外存</strong>，最后载入目标页面。
              </>
            ) : (
              "我的作答：通过 LRU 算法淘汰最久未使用的页面，然后把目标页面载入该物理页框。"
            )}
          </p>
        </div>

        {/* Diagnostic Agent Pinpoint Panel (full border + soft tint, no rounded one-sided bar) */}
        <div
          className="rounded-[12px] border p-region flex flex-col gap-inline"
          style={{
            backgroundColor: isRevised
              ? "color-mix(in srgb, var(--verified) 7%, var(--surface))"
              : "color-mix(in srgb, var(--accent) 6%, var(--surface))",
            borderColor: isRevised
              ? "color-mix(in srgb, var(--verified) 30%, var(--border))"
              : "color-mix(in srgb, var(--accent) 30%, var(--border))",
          }}
        >
          <div className="flex items-center justify-between gap-stack text-[14px]">
            <span className="font-semibold" style={{ color: isRevised ? "var(--verified)" : "var(--accent)" }}>
              {isRevised ? "关键条件补齐 · 本次复核观察已记录" : "你漏掉了一个关键条件"}
            </span>
            <span className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
              教练点评示意
            </span>
          </div>
          <p className="m-0 text-[14px]" style={{ color: "var(--ink)" }}>
            {isRevised ? (
              <>
                置换选择和<strong>脏页写回判断</strong>都答全了。这次无提示作答已记入观察记录，后续按遗忘节奏拉长下次复查间隔。
              </>
            ) : (
              <>
                你答对了页面置换这一步。覆盖之前还要检查<strong>修改位（Dirty Bit）</strong>：如果页面被改过，必须先写回外存再覆盖。
              </>
            )}
          </p>
          <div
            className="pt-stack border-t flex flex-wrap items-center justify-between gap-stack text-[13px]"
            style={{ borderColor: "var(--border)" }}
          >
            <button
              type="button"
              onClick={() => setRevised(!isRevised)}
              className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-semibold cursor-pointer hover:underline bg-transparent border-0 p-0"
              style={{ color: isRevised ? "var(--ink-secondary)" : "var(--primary)" }}
            >
              {isRevised ? (
                <>
                  <RotateCcw className="w-3.5 h-3.5" aria-hidden="true" />
                  <span>切回漏答态</span>
                </>
              ) : (
                <>
                  <span>补上「修改位」判断，看复核</span>
                  <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
                </>
              )}
            </button>
            {onStepChange && (
              <button
                type="button"
                onClick={() => onStepChange("review", true)}
                className="inline-flex items-center gap-tight min-h-[44px] sm:min-h-[36px] font-medium cursor-pointer hover:underline bg-transparent border-0 p-0"
                style={{ color: "var(--ink-secondary)" }}
              >
                <span>看它如何排进复习队列</span>
                <ArrowRight className="w-3.5 h-3.5" aria-hidden="true" />
              </button>
            )}
          </div>
        </div>
      </div>
    );
  }

  // review (synced with train revised state, neutral observation terminology matching TodayDeskPage)
  const observedCount = isRevised ? 10 : 9;
  const pendingCount = 2;
  const weakCount = isRevised ? 0 : 1;

  return (
    <div className="flex flex-col gap-group">
      <div className="flex flex-col gap-inline">
        <div className="flex items-baseline justify-between gap-region text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            本周学习观察 · 虚拟内存专题
          </span>
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            {observedCount} / 12 已有观察
          </span>
        </div>
        <div
          className="h-2 w-full rounded-full overflow-hidden flex gap-tight"
          style={{ backgroundColor: "var(--surface-subtle)" }}
          role="img"
          aria-label={`已有观察 ${observedCount} 项，待巩固 ${pendingCount} 项，上次漏答 ${weakCount} 项`}
        >
          <span className="h-full rounded-l-full transition-[width] duration-300" style={{ width: `${(observedCount / 12) * 100}%`, backgroundColor: "var(--verified)" }} />
          <span className={`h-full transition-[width] duration-300 ${weakCount === 0 ? "rounded-r-full" : ""}`} style={{ width: `${(pendingCount / 12) * 100}%`, backgroundColor: "var(--primary)" }} />
          {weakCount > 0 && (
            <span className="h-full rounded-r-full transition-[width] duration-300" style={{ width: `${(weakCount / 12) * 100}%`, backgroundColor: "var(--accent)" }} />
          )}
        </div>
        <div className="flex flex-wrap items-center gap-x-region gap-y-tight text-[13px]" style={{ color: "var(--ink-muted)" }}>
          <span className="inline-flex items-center gap-tight">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--verified)" }} />
            已有观察 {observedCount}
          </span>
          <span className="inline-flex items-center gap-tight">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--primary)" }} />
            待巩固 {pendingCount}
          </span>
          <span className="inline-flex items-center gap-tight">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--accent)" }} />
            上次漏答 {weakCount}
          </span>
        </div>
      </div>

      {/* Spaced Review Timeline (outer region 16px > inner row stack 12px >= row gap stack 12px) */}
      <div
        className="rounded-[12px] p-region divide-y"
        style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
      >
        <div
          className="px-stack py-stack rounded-[8px] flex items-center justify-between gap-stack transition-colors duration-200"
          style={{
            backgroundColor: highlightFromTrain ? "var(--surface)" : "transparent",
          }}
        >
          <div className="flex items-center gap-stack min-w-0">
            <span
              className="w-2.5 h-2.5 rounded-full shrink-0"
              style={{ backgroundColor: isRevised ? "var(--verified)" : "var(--accent)" }}
            />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                缺页置换与脏页写回边界
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                {isRevised
                  ? "刚刚补齐「修改位」并复核 · 下次复查按动态间隔拉长"
                  : highlightFromTrain
                    ? "来自刚才漏答的「修改位」条件 · 自动提前排期"
                    : "上次漏答条件，建议提前复查"}
              </div>
            </div>
          </div>
          <span
            className="shrink-0 text-[13px] font-semibold"
            style={{ color: isRevised ? "var(--verified)" : "var(--accent)" }}
          >
            {isRevised ? "已延期复查" : "今日到期"}
          </span>
        </div>

        <div className="px-stack py-stack flex items-center justify-between gap-stack">
          <div className="flex items-center gap-stack min-w-0">
            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: "var(--primary)" }} />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                TLB 未命中与多级页表访存次数
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                无提示回忆检验
              </div>
            </div>
          </div>
          <span className="shrink-0 text-[13px] font-medium" style={{ color: "var(--primary)" }}>
            2 天后
          </span>
        </div>

        <div className="px-stack py-stack flex items-center justify-between gap-stack">
          <div className="flex items-center gap-stack min-w-0">
            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: "var(--verified)" }} />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                多级页表压缩常驻内存原理
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                已有多次无提示观察记录
              </div>
            </div>
          </div>
          <span className="shrink-0 text-[13px] font-medium" style={{ color: "var(--verified)" }}>
            较长间隔
          </span>
        </div>
      </div>
    </div>
  );
}
