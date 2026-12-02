// Test-only stand-in for @tanstack/react-query. Bundled into the page-render tests.
function refetch() {
  globalThis.__UI_STATE__.refetches = (globalThis.__UI_STATE__.refetches ?? 0) + 1;
}

export function useQuery(options = {}) {
  const state = globalThis.__UI_STATE__ ?? {};
  const key = options.queryKey?.[0] ?? "";
  if (state.pendingKeys?.includes(key)) {
    return {
      isPending: true,
      isError: false,
      isSuccess: false,
      status: "pending",
      data: undefined,
      error: null,
      refetch,
    };
  }
  if (state.errorKeys?.includes(key)) {
    return {
      isPending: false,
      isError: true,
      isSuccess: false,
      status: "error",
      data: undefined,
      error: new Error(state.errorMessage ?? "Network offline"),
      refetch,
    };
  }
  const data = state.data?.[key] ?? { items: [], total: 0, page: 1, page_size: 20 };
  return {
    isPending: false,
    isError: false,
    isSuccess: true,
    status: "success",
    data,
    error: null,
    refetch,
  };
}

export function useQueryClient() {
  return {
    invalidateQueries() {},
    removeQueries() {},
    setQueryData() {},
    getQueryData() {},
  };
}

export function useMutation() {
  return {
    mutate() {},
    mutateAsync: async () => ({}),
    isPending: false,
    isError: false,
    error: null,
    reset() {},
  };
}
