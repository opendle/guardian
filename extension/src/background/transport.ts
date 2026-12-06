// Shared transport contract for background runtimes (WebSocket on Chrome, native messaging on Safari).
import type { AppToExt, ExtToApp, HelloAck } from "../shared/protocol";

export interface Transport {
  start(): Promise<void> | void;
  isReady(): boolean;
  nextId(): string;
  send(msg: ExtToApp): boolean;
  request(msg: ExtToApp & { id: string }, timeoutMs?: number): Promise<AppToExt>;
}

export interface TransportHooks {
  onReady(ack: HelloAck): void;
  onClosed(): void;
  onMessage(msg: AppToExt): void;
}
