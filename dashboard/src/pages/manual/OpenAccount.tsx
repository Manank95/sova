import { useState } from "react";
import { openManualAccount } from "../../api/manual";
import type { Money } from "../../api/types";
import { formatAmount } from "../../lib/format";
import { Button, Icon, Panel, TextField, useToast } from "../../ui";
import { useAttempt } from "./useAttempt";

const MIN = 100;
const MAX = 10_000_000;

/** The first visit: how much paper money the account starts with. */
export function OpenAccount({ suggested }: { suggested: Money }) {
  const toast = useToast();
  const [amount, setAmount] = useState(String(Number(suggested.amount ?? 10_000)));
  const value = Number(amount);
  const ready = amount.trim() !== "" && Number.isFinite(value) && value >= MIN && value <= MAX;
  const { send, retry, reset, state, failure, locked } = useAttempt({
    onDone: (result) => toast(`Your manual account is open with ${formatAmount(Number(result.after?.amount), suggested.currency)} of paper money.`),
  });
  return (
    <Panel title="Open your manual account" hint="Its own paper money, apart from the strategies: neither can use the other's.">
      <form
        className="flex max-w-measure flex-col items-start gap-gap"
        onSubmit={(event) => {
          event.preventDefault();
          if (locked) void retry();
          else if (ready) void send(openManualAccount(amount.trim()));
        }}
      >
        <fieldset disabled={locked} className="m-0 min-w-0 border-0 p-0">
          <TextField label={`Starting amount, ${suggested.currency}`} type="number" min={MIN} max={MAX} step={1000} value={amount} onChange={setAmount} help="This cannot be changed later, so results stay comparable." className="w-64" />
        </fieldset>
        {failure && (
          <p role="alert" className="m-0 flex items-start gap-1.5 text-ui">
            <Icon name="fault" className="mt-0.5 shrink-0 text-fault" />
            {failure}
          </p>
        )}
        <div className="flex gap-2">
          <Button type="submit" variant="primary" disabled={!locked && !ready} state={state}>
            {locked ? "Try again" : "Open account"}
          </Button>
          {locked && <Button onClick={reset}>Start over</Button>}
        </div>
      </form>
    </Panel>
  );
}
