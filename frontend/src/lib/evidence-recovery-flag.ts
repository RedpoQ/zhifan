export const EVIDENCE_RECOVERY_V1_STORAGE_KEY = 'zhifan.evidence-recovery-v1'

export function isEvidenceRecoveryV1Enabled(): boolean {
  if (import.meta.env?.VITE_ZHIFAN_EVIDENCE_RECOVERY_V1 === '1') {
    return true
  }
  if (typeof window === 'undefined') return false
  try {
    const raw = window.localStorage.getItem(EVIDENCE_RECOVERY_V1_STORAGE_KEY)
    return raw === '1' || raw === 'true' || raw === 'on'
  } catch {
    return false
  }
}
