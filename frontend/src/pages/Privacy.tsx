import { useEffect, useState } from "react";
import { api, type LedgerResponse } from "../api";
import { ConfirmDialog } from "../components/ConfirmDialog";
import { EmptyState } from "../components/EmptyState";
import { HeldData } from "../components/HeldData";
import { useScan } from "../scan-context";

const RULES: Record<string, string> = {
  known_platform: "Known recruiting platform",
  trusted_sender: "Sender you approved earlier",
  approved_by_you: "You approved it in Review",
};

export function Privacy() {
  const { version, refresh, status } = useScan();
  const [data, setData] = useState<LedgerResponse | null>(null);
  const [confirming, setConfirming] = useState(false);
  const [resetting, setResetting] = useState(false);
  useEffect(() => { api.ledger().then(setData); }, [version]);

  return (
    <div className="page">
      <div className="page-head">
        <div>
          <h1>Privacy</h1>
          <p className="muted">Every email JobTrail opened, why it opened it, and exactly what it kept. Everything else is skipped without being read.</p>
        </div>
        <div className="row-actions">
          {status?.demo && <button className="btn" onClick={() => setResetting(true)} title="Demo mode: clear scanned data but keep your Settings">Reset scan data</button>}
          <button className="btn btn-danger" onClick={() => setConfirming(true)}>Delete all</button>
        </div>
      </div>
      {status?.demo && (
      <ConfirmDialog
          open={resetting} title="Reset scan data?" confirmLabel="Reset scan data" danger
          onCancel={() => setResetting(false)}
          onConfirm={async () => { await api.resetScanData(); setResetting(false); refresh(); }}
        >
          Removes applications, the ledger, review and quarantine items, and remembered senders, so the next scan starts fresh. <strong>Your Settings are kept</strong> (including the demo defences toggle).
        </ConfirmDialog>
      )}
      <ConfirmDialog
        open={confirming} title="Delete everything JobTrail holds?" confirmLabel="Delete all" danger
        onCancel={() => setConfirming(false)}
        onConfirm={async () => { await api.deleteAll(); setConfirming(false); refresh(); }}
      >
        This permanently removes every application, the access ledger, review and quarantine items, and your settings from this computer. It can't be undone.
      </ConfirmDialog>
      {data && (
        <div className="card">
          <h2>Access ledger</h2>
          <p className="muted small">
            {data.entries.length} email{data.entries.length === 1 ? "" : "s"} opened · {data.skipped_unopened_total} skipped unopened across all scans.
            Full email text is never stored: a quarantined email keeps only the short excerpt shown with it.
          </p>
          {data.entries.length === 0 ? (
            <EmptyState title="Nothing opened yet"><p>Run a scan and each opened email will be listed here.</p></EmptyState>
          ) : (
            <table className="data">
              <thead><tr><th>Opened</th><th>Sender</th><th>Subject</th><th>Why</th><th>What was stored</th></tr></thead>
              <tbody>
                {data.entries.map((e) => (
                  <tr key={e.id}>
                    <td className="muted small">{new Date(e.opened_at).toLocaleString("en-GB", { day: "numeric", month: "short", hour: "2-digit", minute: "2-digit" })}</td>
                    <td className="small">{e.redacted ? <em className="muted">redacted</em> : e.sender}</td>
                    <td className="small">{e.redacted ? <em className="muted">redacted</em> : e.subject}</td>
                    <td className="small">{RULES[e.rule] ?? e.rule}</td>
                    <td className="small"><code>{e.stored_summary}</code></td>
                  </tr>
                ))}
              </tbody>
            </table>
          )}
        </div>
      )}
      <HeldData />
    </div>
  );
}
