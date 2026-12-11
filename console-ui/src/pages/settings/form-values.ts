import type { LiveBootstrap, ModelProfiles } from "../../api/live-data";

export function settingsValues(data: LiveBootstrap, profiles: ModelProfiles) {
  return {
    profile: profiles.active,
    model: profiles.models[profiles.active],
    searchModel: data.config.searchModel || "",
    searchEndpoint: data.config.searchEndpoint || { protocol: "kouri" as const, url: "", params: "{}" },
    onlineLookupEnabled: data.config.onlineLookupEnabled,
    imageModel: data.config.imageModel || "",
    aggregation: data.config.aggregation || {
      enabled: false,
      quiet_seconds: 7,
      max_seconds: 20,
    },
    vision: data.config.vision || { enabled: false, model: "" },
    nativeReplyProbability: data.config.nativeReplyProbability,
    contextLimit: data.config.contextBudget.recent_turns,
    pacing: Object.fromEntries(
      Object.entries(data.config.pacing).filter(([key]) =>
        [
          "first_delay_min",
          "first_delay_max",
          "interval_min",
          "interval_max",
          "max_bubbles",
          "max_characters",
          "cooldown_seconds",
          "window_seconds",
          "max_rounds",
        ].includes(key),
      ),
    ),
  };
}
