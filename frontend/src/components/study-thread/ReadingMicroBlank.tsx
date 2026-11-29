import { MicroBlank } from '@/components/workspace-host/openui/local-learning'

// Only use answers literally present in the text. Bound the prompt and answer so the check stays short.
const parameter = /^([\p{L}_][\p{L}\p{N}_ ]{0,23})\s*=\s*([+-]?\d{1,12}(?:\.\d{1,8})?)$/u
const definition = /^([\p{L}\p{N}][\p{L}\p{N} _-]{0,19}?)\s*是指\s*([^。！？\n]{4,56})(?=[。！？]|$)/u

export function ReadingMicroBlank({ text }: { text: string }) {
  for (const line of text.split('\n')) {
    const trimmed = line.trim()
    const assignment = parameter.exec(trimmed)
    if (assignment) {
      const [, label, answer] = assignment
      return <MicroBlank key={trimmed} prompt={`按本段填写 ${label.trim()} = ____`} answers={[answer]} />
    }

    const match = definition.exec(trimmed)
    if (match) {
      const [, answer, clue] = match
      return <MicroBlank key={trimmed} prompt={`按本段填术语：____ 是指${clue.trim()}。`} answers={[answer]} />
    }
  }

  return null
}
