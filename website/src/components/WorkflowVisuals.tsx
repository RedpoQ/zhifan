import { useState } from "react";
import { ArrowRight, RotateCcw } from "lucide-react";

export type StepKey = "organize" | "understand" | "train" | "review";

const ORGANIZE_NODES = [
  {
    id: "n1",
    code: "01",
    title: "地址空间",
    status: "已验证",
    tone: "var(--verified)",
    detail: "已完成闭卷验证 · 为「TLB 与页表」提供基础寻址概念。",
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
    status: "待复习",
    tone: "var(--accent)",
    detail: "上次试答漏掉修改位（Dirty Bit）写回判断 · 已排入今日复习。",
  },
] as const;

export function WorkflowVisual({
  step,
  onStepChange,
  highlightFromTrain = false,
}: {
  step: StepKey;
  onStepChange?: (next: StepKey, fromTrain?: boolean) => void;
  highlightFromTrain?: boolean;
}) {
  const [selectedNode, setSelectedNode] = useState<string>("n3");
  const [revised, setRevised] = useState(false);

  const activeNode = ORGANIZE_NODES.find((n) => n.id === selectedNode) ?? ORGANIZE_NODES[2];

  if (step === "organize") {
    return (
      <div className="flex flex-col gap-5">
        <div className="flex items-baseline justify-between gap-4 text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            知识结构图 · 操作系统：虚拟内存
          </span>
          <span style={{ color: "var(--ink-muted)" }}>点击节点查看单元状态</span>
        </div>

        {/* Clean Interactive SVG Knowledge Dependency Graph */}
        <div
          className="hidden sm:block rounded-[12px] border p-4"
          style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
        >
          <svg
            viewBox="0 0 560 156"
            className="w-full h-auto block"
            role="img"
            aria-label="虚拟内存章节前置依赖结构图"
          >
            <defs>
              <marker id="wf-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
              <marker id="wf-arrow-primary" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--primary)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
            </defs>

            {/* Edges */}
            <path d="M126 52 H174" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd="url(#wf-arrow)" />
            <path d="M312 52 H360" stroke="var(--primary)" strokeWidth="1.6" markerEnd="url(#wf-arrow-primary)" />
            <path d="M243 80 V116 H360" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeDasharray="4 4" markerEnd="url(#wf-arrow)" />

            {/* Node 1 */}
            <g className="cursor-pointer" onClick={() => setSelectedNode("n1")}>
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
              <text x="20" y="47" fill="var(--ink)" fontSize="13" fontWeight="600">01 地址空间</text>
              <text x="20" y="66" fill="var(--verified)" fontSize="12">已验证</text>
            </g>

            {/* Node 2 */}
            <g className="cursor-pointer" onClick={() => setSelectedNode("n2")}>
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
              <text x="190" y="47" fill="var(--ink)" fontSize="13" fontWeight="600">02 TLB 与页表</text>
              <text x="190" y="66" fill="var(--ink-secondary)" fontSize="12">前置概念 · 已读</text>
            </g>

            {/* Node 3 */}
            <g className="cursor-pointer" onClick={() => setSelectedNode("n3")}>
              <rect
                x="364"
                y="24"
                width="186"
                height="56"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n3" ? "var(--primary)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n3" ? "2" : "1.2"}
              />
              <circle cx="378" cy="43" r="3.5" fill="var(--primary)" />
              <text x="388" y="47" fill="var(--ink)" fontSize="13" fontWeight="700">03 缺页异常处理</text>
              <text x="378" y="66" fill="var(--primary)" fontSize="12" fontWeight="500">学到这里 · 3 条摘录</text>
            </g>

            {/* Node 4 */}
            <g className="cursor-pointer" onClick={() => setSelectedNode("n4")}>
              <rect
                x="364"
                y="92"
                width="186"
                height="48"
                rx="10"
                fill="var(--surface)"
                stroke={selectedNode === "n4" ? "var(--accent)" : "var(--border-strong)"}
                strokeWidth={selectedNode === "n4" ? "2" : "1.2"}
              />
              <circle cx="378" cy="116" r="3.5" fill="var(--accent)" />
              <text x="388" y="120" fill="var(--ink)" fontSize="13" fontWeight="600">04 页面置换与脏页</text>
              <text x="514" y="120" fill="var(--accent)" fontSize="12" fontWeight="500">待补</text>
            </g>
          </svg>
        </div>

        <ol className="sm:hidden m-0 p-0 list-none space-y-2.5 text-[14px]">
          {ORGANIZE_NODES.map((node) => {
            const active = node.id === selectedNode;
            return (
              <li key={node.id}>
                <button
                  type="button"
                  onClick={() => setSelectedNode(node.id)}
                  className="w-full min-h-[44px] flex flex-wrap items-baseline justify-between gap-x-3 rounded-[10px] border p-3 text-left cursor-pointer"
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

        <div className="flex items-center justify-between gap-4 text-[14px]" style={{ color: "var(--ink-secondary)" }}>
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
      <div className="flex flex-col gap-4">
        <div className="flex items-baseline justify-between gap-4 text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            概念流程图 · 缺页如何恢复现场
          </span>
          <span style={{ color: "var(--ink-muted)" }}>白板图解 · 原文第 3 节</span>
        </div>

        {/* Visual Concept Flow Diagram */}
        <div
          className="hidden sm:block rounded-[12px] border p-4"
          style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
        >
          <svg
            viewBox="0 0 560 124"
            className="w-full h-auto block"
            role="img"
            aria-label="缺页异常处理与指令重执行概念流程图"
          >
            <defs>
              <marker id="cf-arrow" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--border-strong)" strokeWidth="1.4" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
              <marker id="cf-loop" viewBox="0 0 8 8" refX="7" refY="4" markerWidth="6" markerHeight="6" orient="auto">
                <path d="M1 1.2L6.8 4L1 6.8" fill="none" stroke="var(--primary)" strokeWidth="1.5" strokeLinecap="round" strokeLinejoin="round" />
              </marker>
            </defs>

            <rect x="8" y="16" width="102" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="59" y="42" textAnchor="middle" fill="var(--ink)" fontSize="12.5" fontWeight="600">访问虚拟地址</text>

            <path d="M110 38 H144" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd="url(#cf-arrow)" />

            <rect x="148" y="16" width="118" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="207" y="42" textAnchor="middle" fill="var(--ink)" fontSize="12.5" fontWeight="600">有效位 = 0 缺页</text>

            <path d="M266 38 H300" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd="url(#cf-arrow)" />

            <rect x="304" y="16" width="112" height="44" rx="9" fill="var(--surface)" stroke="var(--border)" strokeWidth="1.2" />
            <text x="360" y="42" textAnchor="middle" fill="var(--ink)" fontSize="12.5" fontWeight="600">内核换入页面</text>

            <path d="M416 38 H448" stroke="var(--border-strong)" strokeWidth="1.4" markerEnd="url(#cf-arrow)" />

            <rect x="452" y="16" width="100" height="44" rx="9" fill="var(--surface)" stroke="var(--primary)" strokeWidth="1.6" />
            <text x="502" y="42" textAnchor="middle" fill="var(--primary)" fontSize="12.5" fontWeight="700">更新页表</text>

            {/* Feedback return loop */}
            <path
              d="M502 60 V96 H59 V64"
              fill="none"
              stroke="var(--primary)"
              strokeWidth="1.5"
              strokeDasharray="5 4"
              markerEnd="url(#cf-loop)"
            />
            <rect x="200" y="84" width="166" height="24" rx="6" fill="var(--surface)" stroke="var(--border)" strokeWidth="1" />
            <text x="283" y="100" textAnchor="middle" fill="var(--primary)" fontSize="12" fontWeight="600">
              关键：返回并重执行原指令
            </text>
          </svg>
        </div>

        <ol className="sm:hidden list-decimal list-inside space-y-2 rounded-[12px] bg-[var(--surface-subtle)] p-4 text-[14px]">
          <li>访问虚拟地址，发现页面不在内存</li>
          <li>内核将页面调入内存</li>
          <li>更新页表</li>
          <li className="font-semibold text-[var(--primary)]">返回并重新执行原指令</li>
        </ol>

        {/* Paired confirmed personal note */}
        <div className="rounded-[10px] border p-4" style={{ borderColor: "var(--border)" }}>
          <div className="flex items-center justify-between gap-3 text-[14px] mb-1">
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
      <div className="flex flex-col gap-4">
        <div className="flex items-baseline justify-between gap-4 text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            变式简答题 · 原文已遮蔽
          </span>
          <span style={{ color: "var(--ink-muted)" }}>无提示作答</span>
        </div>

        <div
          className="rounded-[10px] border p-4 flex flex-col gap-2.5"
          style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
        >
          <p className="m-0 text-[15px] font-medium" style={{ color: "var(--ink)" }}>
            题目：当物理内存已没有空闲页框时，缺页处理流程会多出哪两个关键判断？
          </p>
          <p className="m-0 pt-2.5 border-t text-[14px]" style={{ borderColor: "var(--border)", color: "var(--ink-secondary)" }}>
            {revised ? (
              <>
                补全后作答：先通过 LRU 算法选中淘汰页，再<strong style={{ color: "var(--ink)" }}>检查其修改位（Dirty Bit），若已修改则先写回外存</strong>，最后载入目标页面。
              </>
            ) : (
              "我的作答：通过 LRU 算法淘汰最久未使用的页面，然后把目标页面载入该物理页框。"
            )}
          </p>
        </div>

        {/* Diagnostic Agent Pinpoint Card with interactive revise-and-verify toggle */}
        <div
          className="rounded-[10px] border p-4 flex flex-col gap-2"
          style={{
            backgroundColor: "var(--surface)",
            borderColor: "var(--border)",
            borderLeftWidth: "3px",
            borderLeftColor: revised ? "var(--verified)" : "var(--accent)",
          }}
        >
          <div className="flex items-center justify-between gap-3 text-[14px]">
            <span className="font-semibold" style={{ color: revised ? "var(--verified)" : "var(--accent)" }}>
              {revised ? "边界补齐 · 教练复核通过" : "你漏掉了一个关键条件"}
            </span>
            <span className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
              教练点评示意
            </span>
          </div>
          <p className="m-0 text-[14px]" style={{ color: "var(--ink)" }}>
            {revised ? (
              <>
                置换选择和<strong>脏页写回判断</strong>都答全了。这次复核证据已记入学习记录，下次间隔延后至 <strong>4 天后</strong>再检。
              </>
            ) : (
              <>
                你答对了页面置换这一步。覆盖之前还要检查<strong>修改位（Dirty Bit）</strong>：如果页面被改过，必须先写回外存再覆盖。
              </>
            )}
          </p>
          <div
            className="pt-2.5 border-t flex flex-wrap items-center justify-between gap-3 text-[13px]"
            style={{ borderColor: "var(--border)" }}
          >
            <button
              type="button"
              onClick={() => setRevised((v) => !v)}
              className="inline-flex items-center gap-1.5 min-h-[36px] font-semibold cursor-pointer hover:underline bg-transparent border-0 p-0"
              style={{ color: revised ? "var(--ink-secondary)" : "var(--primary)" }}
            >
              {revised ? (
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
                className="inline-flex items-center gap-1 min-h-[36px] font-medium cursor-pointer hover:underline bg-transparent border-0 p-0"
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

  // review
  return (
    <div className="flex flex-col gap-5">
      {/* Mastery progress bar */}
      <div className="flex flex-col gap-2.5">
        <div className="flex items-baseline justify-between gap-4 text-[14px]">
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            本周掌握证据 · 虚拟内存专题
          </span>
          <span className="font-semibold" style={{ color: "var(--ink)" }}>
            9 / 12 已验证
          </span>
        </div>
        <div
          className="h-2 w-full rounded-full overflow-hidden flex gap-0.5"
          style={{ backgroundColor: "var(--surface-subtle)" }}
          aria-label="已验证 9 项，待巩固 2 项，薄弱项 1 项"
        >
          <span className="h-full rounded-l-full" style={{ width: "75%", backgroundColor: "var(--verified)" }} />
          <span className="h-full" style={{ width: "16.5%", backgroundColor: "var(--primary)" }} />
          <span className="h-full rounded-r-full" style={{ width: "8.5%", backgroundColor: "var(--accent)" }} />
        </div>
        <div className="flex items-center gap-5 text-[13px]" style={{ color: "var(--ink-muted)" }}>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--verified)" }} />
            已验证 9
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--primary)" }} />
            待巩固 2
          </span>
          <span className="inline-flex items-center gap-1.5">
            <span className="w-2 h-2 rounded-full" style={{ backgroundColor: "var(--accent)" }} />
            薄弱卡点 1
          </span>
        </div>
      </div>

      {/* Spaced Review Timeline */}
      <div
        className="rounded-[12px] border p-4 divide-y"
        style={{ backgroundColor: "var(--surface-subtle)", borderColor: "var(--border)" }}
      >
        <div
          className="pb-3 flex items-center justify-between gap-4 rounded-[8px] transition-colors"
          style={
            highlightFromTrain
              ? {
                  backgroundColor: "var(--surface)",
                  borderLeft: "3px solid var(--accent)",
                  padding: "10px 12px",
                  marginBottom: "8px",
                }
              : undefined
          }
        >
          <div className="flex items-center gap-3 min-w-0">
            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: "var(--accent)" }} />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                缺页置换与脏页写回边界
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                {highlightFromTrain ? "来自刚才漏答的「修改位」条件 · 自动提前排期" : "上次漏答，提前复习"}
              </div>
            </div>
          </div>
          <span className="shrink-0 text-[13px] font-semibold" style={{ color: "var(--accent)" }}>
            今日到期
          </span>
        </div>

        <div className="py-3 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: "var(--primary)" }} />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                TLB 未命中与多级页表访存次数
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                第 2 次无提示回忆检验
              </div>
            </div>
          </div>
          <span className="shrink-0 text-[13px] font-medium" style={{ color: "var(--primary)" }}>
            2 天后
          </span>
        </div>

        <div className="pt-3 flex items-center justify-between gap-4">
          <div className="flex items-center gap-3 min-w-0">
            <span className="w-2.5 h-2.5 rounded-full shrink-0" style={{ backgroundColor: "var(--verified)" }} />
            <div className="min-w-0">
              <div className="text-[14px] font-semibold truncate" style={{ color: "var(--ink)" }}>
                多级页表压缩常驻内存原理
              </div>
              <div className="text-[13px]" style={{ color: "var(--ink-muted)" }}>
                已连续 2 次通过边界追问
              </div>
            </div>
          </div>
          <span className="shrink-0 text-[13px] font-medium" style={{ color: "var(--verified)" }}>
            7 天后巩固
          </span>
        </div>
      </div>
    </div>
  );
}
