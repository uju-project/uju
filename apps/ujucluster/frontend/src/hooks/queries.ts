import { keepPreviousData, useMutation, useQuery, useQueryClient } from "@tanstack/react-query";
import { pick } from "@uju/board-ui/i18n";
import { api } from "@/api/client";
import { type ShowToast, useToast } from "@/components/Toast";
import { COMMON } from "@/lib/messages";

/** 목록과 상세를 다시 읽는 간격(ms)입니다. */
const REFRESH = { refetchInterval: 5000 };

export const useMe = () => useQuery({ queryKey: ["me"], queryFn: api.me, staleTime: Infinity });

/** 작업 목록입니다. 내 작업과 전체를 바꾸면 새 목록이 올 때까지 이전 목록을 줍니다. 그래야 스크롤 위치가 남습니다. */
export const useJobs = (mine: boolean) =>
  useQuery({
    queryKey: ["jobs", mine],
    queryFn: () => api.jobs(mine),
    placeholderData: keepPreviousData,
    ...REFRESH,
  });

/** 작업 하나입니다. `id` 를 바꾸면 새 작업이 올 때까지 이전 작업을 주므로 호출부가 `data.id` 를 확인합니다. */
export const useJob = (id: number) =>
  useQuery({ queryKey: ["job", id], queryFn: () => api.job(id), placeholderData: keepPreviousData, ...REFRESH });

export const useNodes = () => useQuery({ queryKey: ["nodes"], queryFn: api.nodes, ...REFRESH });

export const useCredentials = () => useQuery({ queryKey: ["credentials"], queryFn: api.credentials, ...REFRESH });

export const useAudit = (limit: number) =>
  useQuery({ queryKey: ["audit", limit], queryFn: () => api.audit(limit), ...REFRESH });

/**
 * 조정자의 상태를 바꾸는 요청입니다. 끝나면 결과를 알리고 모든 데이터를 다시 읽습니다.
 *
 * `label` 은 결과에 적는 동작의 이름입니다. `report` 를 주면 화면 위쪽의 알림 대신 그 함수로 알립니다.
 */
export function useAction<T>(label: string, request: (argument: T) => Promise<unknown>, report?: ShowToast) {
  const client = useQueryClient();
  const toast = useToast();
  const say = report ?? toast;
  return useMutation({
    mutationFn: request,
    onSuccess: () => say(pick(COMMON).actionDone(label)),
    onError: (error) => say(pick(COMMON).actionFailed(label, error.message), { error: true }),
    onSettled: () => client.invalidateQueries(),
  });
}
