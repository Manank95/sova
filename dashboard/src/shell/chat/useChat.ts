import { useQueryClient } from "@tanstack/react-query";
import { useSyncExternalStore } from "react";
import { chatStoreFor, type ChatState, type ChatStore } from "./store";

/** The chat store and its current state. */
export function useChat(): { store: ChatStore; state: ChatState } {
  const store = chatStoreFor(useQueryClient());
  const state = useSyncExternalStore(store.subscribe, store.get);
  return { store, state };
}
