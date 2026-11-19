import { OPENUI_ARTIFACT_SCHEMA_VERSION } from '@/lib/workspace/openui/artifact'
import { OPENUI_CATALOG_VERSION } from '@/lib/workspace/openui/catalog'

export const SUBNET_CHALLENGE_PROMPT = '两台主机 192.168.1.20 和 192.168.2.50 都使用 /24 掩码。它们在同一子网吗？请写出各自的网络地址。'

const subnetLesson = {
  distinction: '推导检查点：先用掩码算出两个网络地址，再判断是否同网。只比较 IP 的第三段会漏掉掩码的影响。',
  comparison: {
    title: '同一对 IP，只改掩码',
    leftLabel: '/24 · 255.255.255.0',
    rightLabel: '/22 · 255.255.252.0',
    rows: [
      { label: '192.168.1.20 的网络地址', left: '192.168.1.0', right: '192.168.0.0' },
      { label: '192.168.2.50 的网络地址', left: '192.168.2.0', right: '192.168.0.0' },
      { label: '子网关系', left: '网络地址不同，不在同一子网', right: '网络地址相同，在同一子网' },
    ],
  },
  practice: {
    prompt: '换成 /26，192.168.1.62 和 192.168.1.65 的网络地址各是什么？它们在同一子网吗？',
    solution: '/26 的最后一段以 64 为块大小。62 落在 0–63，网络地址是 192.168.1.0；65 落在 64–127，网络地址是 192.168.1.64。因此两者不在同一子网。',
  },
}

export function subnetLessonFor(prompt: string | null) {
  return prompt?.trim() === SUBNET_CHALLENGE_PROMPT ? subnetLesson : null
}

export const subnetExplainerArtifact = {
  artifactId: 'thread-subnet-explainer',
  rendererKind: 'openui',
  schemaVersion: OPENUI_ARTIFACT_SCHEMA_VERSION,
  catalogVersion: OPENUI_CATALOG_VERSION,
  revision: 1,
  ephemeral: true,
  title: '子网掩码如何改变同网判断',
  document: {
    components: [
      { id: 'subnet-breakpoint', component: 'markdown', props: { text: subnetLesson.distinction } },
      { id: 'subnet-comparison', component: 'comparison', props: subnetLesson.comparison },
    ],
  },
}
