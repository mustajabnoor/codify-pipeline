"use client";

import { Eye, EyeOff } from "lucide-react";
import { useId, useState, useTransition } from "react";

import { Button } from "@/components/ui/button";
import { Input } from "@/components/ui/input";
import { Label } from "@/components/ui/label";
import type { KeyField } from "@/lib/integrations";
import { formatDateTime } from "@/lib/labels";

import { removeKey, revealKey, saveKey } from "./actions";

export type SavedKey = {
  is_set: boolean;
  hint: string | null;
  updated_by: string | null;
  updated_at: string;
};

/** One API key: hidden by default. "Show" fetches a saved key only when
 * pressed; hiding it again clears it from the page. */
export function KeyRow({ field, saved }: { field: KeyField; saved: SavedKey | null }) {
  const id = useId();
  const isSet = saved?.is_set ?? false;
  const [value, setValue] = useState("");
  // The saved value, once revealed; typing over it makes it an edit.
  const [revealed, setRevealed] = useState<string | null>(null);
  const [visible, setVisible] = useState(false);
  const [message, setMessage] = useState<{
    error: boolean;
    text: string;
  } | null>(null);
  const [pending, startTransition] = useTransition();

  const forget = () => {
    setValue("");
    setRevealed(null);
    setVisible(false);
  };

  const toggle = () => {
    setMessage(null);
    if (visible) {
      if (revealed !== null && value === revealed) forget();
      else setVisible(false);
      return;
    }
    if (!isSet || value) {
      setVisible(true);
      return;
    }
    startTransition(async () => {
      const result = await revealKey(field.key);
      if (result.ok && result.value !== undefined) {
        setValue(result.value);
        setRevealed(result.value);
        setVisible(true);
      } else {
        setMessage({
          error: true,
          text: result.error ?? "Could not load the key.",
        });
      }
    });
  };

  const save = () => {
    setMessage(null);
    startTransition(async () => {
      const result = await saveKey(field.key, value);
      if (result.ok) {
        forget();
        setMessage({ error: false, text: "Saved." });
      } else {
        setMessage({ error: true, text: result.error ?? "Could not save." });
      }
    });
  };

  const remove = () => {
    if (
      !window.confirm(`Remove the ${field.label}? Runs fall back to the ${field.envVar} GitHub secret, if one is set.`)
    )
      return;
    setMessage(null);
    startTransition(async () => {
      const result = await removeKey(field.key);
      if (result.ok) {
        forget();
        setMessage({ error: false, text: "Removed." });
      } else {
        setMessage({ error: true, text: result.error ?? "Could not remove." });
      }
    });
  };

  const changed = value.trim() !== "" && value !== revealed;

  return (
    <div className="space-y-1.5">
      <Label htmlFor={id}>{field.label}</Label>
      <form
        className="flex flex-wrap gap-2"
        onSubmit={(event) => {
          event.preventDefault();
          if (changed) save();
        }}
      >
        <div className="flex min-w-0 flex-1 basis-56 gap-2">
          <Input
            id={id}
            type={visible ? "text" : "password"}
            value={value}
            onChange={(event) => setValue(event.target.value)}
            placeholder={isSet ? `Saved${saved?.hint ? ` (ends in ${saved.hint})` : ""}` : "Not set"}
            autoComplete="off"
            spellCheck={false}
            data-1p-ignore
            data-lpignore="true"
            className="font-mono"
            disabled={pending}
          />
          <Button
            type="button"
            variant="outline"
            size="icon"
            onClick={toggle}
            disabled={pending || (!isSet && !value)}
            aria-label={visible ? `Hide ${field.label}` : `Show ${field.label}`}
            title={visible ? "Hide" : "Show"}
          >
            {visible ? <EyeOff /> : <Eye />}
          </Button>
        </div>
        <Button type="submit" disabled={pending || !changed}>
          {isSet ? "Replace" : "Save"}
        </Button>
        {isSet && (
          <Button type="button" variant="ghost" onClick={remove} disabled={pending}>
            Remove
          </Button>
        )}
      </form>
      <p className="text-xs text-muted-foreground">
        {isSet
          ? `Saved by ${saved?.updated_by ?? "unknown"}, ${formatDateTime(saved?.updated_at)}.`
          : `Not set here: runs use the ${field.envVar} GitHub secret, if one is set.`}
        {field.help && ` ${field.help}`}
      </p>
      {message && (
        <p role={message.error ? "alert" : "status"} className={message.error ? "text-xs text-destructive" : "text-xs"}>
          {message.text}
        </p>
      )}
    </div>
  );
}
