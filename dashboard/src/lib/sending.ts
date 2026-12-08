/**
 * A send that failed. `maybeSent`: the provider may have acted even though no
 * answer came back (timeout, lost connection or server error on the call
 * that sends or enrolls), so the draft must not be offered for sending again.
 */
export class SendError extends Error {
  constructor(
    message: string,
    readonly maybeSent = false,
  ) {
    super(message);
  }
}
