import type { LiveBudget } from "../lib/budgets";

const units: Record<string, [string, string]> = {
  stt: ["Audio milliseconds", "Estimated billed seconds"],
  llm: ["Serialized input bytes", "Reserved completion tokens"],
  tts: ["Submitted characters", "UTF-8 bytes"],
};

export function BudgetPanel({ budget, providerExecutionObserved = false }: { budget: LiveBudget | null; providerExecutionObserved?: boolean }) {
  const required = ["stt", "llm", "tts"] as const;
  const complete = !!budget && required.every(provider => {
    const allowance = budget.allowances[provider];
    return allowance?.scope === "live" && allowance.provider === provider && allowance.remaining_requests > 0;
  });
  const readiness = !budget ? "Checking backend allowance status" : budget.error ?
    "Unavailable · allowance ledger error" : !budget.live_enabled ?
    "Disabled · live execution not enabled" : !budget.tracking ?
    "Blocked · live allowance ledger unavailable" : !complete ?
    "Blocked · one or more live allowances are missing or exhausted" :
    providerExecutionObserved ?
      "Live providers completed a turn · billing remains provider-side" :
      "Enabled · live allowances bound · provider access not yet verified";
  return <section aria-label="Application allowances">
    <div className="data-row"><span>Live execution readiness</span><strong>{readiness}</strong></div>
    {!budget ? <p>Allowance status is unavailable.</p> : !budget.tracking ? <p>No live allowances configured.</p> :
      budget.error ? <p role="alert">{budget.error}</p> : Object.entries(budget.allowances).map(([provider, value]) => value ?
        <div key={provider}><div className="data-row"><span>{provider.toUpperCase()} requests</span>
          <strong>{value.used_requests} / {value.max_requests} · {value.remaining_requests} remaining</strong></div>
          <div className="data-row"><span>{units[provider]?.[0] ?? "Input units"} used / allowed</span><strong>{value.used_input} / {value.max_input}</strong></div>
          <div className="data-row"><span>{units[provider]?.[1] ?? "Output units"} used / allowed</span><strong>{value.used_output} / {value.max_output}</strong></div>
          {provider === "llm" && <div className="data-row"><span>Reported input / output tokens</span>
            <strong>{value.reported_input_tokens ?? "unavailable"} / {value.reported_output_tokens ?? "unavailable"}</strong></div>}
          {value.remaining_requests === 0 && <p role="status">Request allowance exhausted.</p>}</div> : null)}
    <p>Application reservations are not actual provider billing. Cost estimates are unavailable; units depend on provider.</p>
  </section>;
}
