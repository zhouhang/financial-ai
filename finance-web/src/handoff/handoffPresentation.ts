import type { HandoffCapabilities } from './types';

export function canSendText(
  s: { text: string; disabled: boolean; focusEditable: boolean | null },
): boolean {
  return Boolean(s.text) && !s.disabled && s.focusEditable === true;
}

export function backendStatusLabel(caps: HandoffCapabilities | undefined): string {
  if (!caps?.backend) return '';
  if (caps.backend === 'playwright') return '兼容模式';
  return '远程操作';
}

export function challengeReasonLabel(reason: string | undefined): string {
  const labels: Record<string, string> = {
    SLIDER_CAPTCHA: '滑块验证',
    SMS_OTP: '短信验证码',
    QR_CONFIRMATION: '扫码确认',
    CAPTCHA: '图形验证码',
    RISK_VERIFICATION: '安全验证',
  };
  const normalized = String(reason || 'RISK_VERIFICATION').toUpperCase();
  return labels[normalized] || '安全验证';
}

export function gestureLockState(gestureActive: boolean): { controlsLocked: boolean } {
  return { controlsLocked: gestureActive };
}
