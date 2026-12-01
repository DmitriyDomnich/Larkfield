import { useQuery } from "@tanstack/react-query";

import { api } from "@/api/client";
import { unwrap } from "@/api/errors";

export function useReviewers() {
  return useQuery({
    queryKey: ["reviewers"],
    queryFn: () => unwrap(api.GET("/reviewers")),
  });
}
