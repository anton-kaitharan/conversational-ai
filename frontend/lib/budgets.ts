export type Allowance = {
  scope: "live"; provider: "stt" | "llm" | "tts";
  max_requests: number; used_requests: number; remaining_requests: number;
  max_input: number; used_input: number; remaining_input: number;
  max_output: number; used_output: number; remaining_output: number;
  reported_input_tokens?: number | null; reported_output_tokens?: number | null;
  reported_reasoning_tokens?: number | null;
};

export type LiveBudget = {
  tracking: boolean; live_enabled: boolean; allowances: Partial<Record<"stt" | "llm" | "tts", Allowance>>;
  error?: string;
};
