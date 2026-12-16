import type { LiveBudget } from "../lib/budgets";

const units: Record<string, [string, string]> = {
  stt: ["Audio milliseconds", "Estimated billed seconds"],
  llm: ["Serialized input bytes", "Reserved completion tokens"],
  tts: ["Submitted characters", "UTF-8 bytes"],
};

export function BudgetPanel({ budget }: { budget: LiveBudget | null }) {
  return <section aria-label="Application allowances">
    <div className="data-row"><span>Live provider readiness</span><strong>Disabled · not verified</strong></div>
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
