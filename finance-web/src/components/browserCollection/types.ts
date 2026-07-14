import type { BrowserCollectionPolicyPayload } from '../browserCollectionPolicy';

export interface BrowserSystemTemplateListItem {
  template_key: string;
  version: number;
  platform_code: string;
  platform_name: string;
  business_type: string;
  display_name: string;
  task_name_suffix: string;
  description?: string;
  verified_at?: string | null;
}

export interface BrowserTemplateConfiguration {
  template: BrowserSystemTemplateListItem;
  credential_schema?: Record<string, unknown>;
  recommended_policy: BrowserCollectionPolicyPayload;
}

export interface CollaborationChannel {
  id: string;
  provider: string;
  channel_code: string;
  name: string;
  is_default?: boolean;
  is_enabled?: boolean;
}

export interface BrowserHandoffCandidate {
  identifier: string;
  display_name: string;
  disambiguation_label?: string;
  provider?: string;
  organization?: string;
  departments?: string[];
}

export interface BrowserCollectionRegistrationPayload {
  shop_name: string;
  template_key: string;
  template_version: number;
  credentials: {
    username: string;
    password: string;
  };
  policy: BrowserCollectionPolicyPayload;
  handoff: {
    channel_config_id: string;
    owner: Pick<BrowserHandoffCandidate, 'identifier' | 'display_name'>;
  };
  idempotency_key: string;
}

export interface BrowserCollectionRegistrationResponse {
  success?: boolean;
  source_id?: string;
  verification_sync_job_id?: string;
  verification_biz_date?: string;
  message?: string;
  detail?: string;
  error?: string;
  [key: string]: unknown;
}
