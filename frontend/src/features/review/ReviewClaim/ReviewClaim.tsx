"use client";

import { useRouter, useSearchParams } from "next/navigation";
import { useEffect, type ReactNode } from "react";

import type { ClaimRead, ClaimStatus, Decision, ReviewRound } from "@/api/types";
import { Alert, AlertDescription } from "@/components/ui/alert";
import { BackLink } from "@/components/widgets/BackLink/BackLink";
import { LoadingSpinner } from "@/components/widgets/LoadingSpinner/LoadingSpinner";
import { NotFoundNotice } from "@/components/widgets/NotFoundNotice/NotFoundNotice";
import { QueryState } from "@/components/widgets/QueryState/QueryState";
import { StatusBadge } from "@/components/widgets/StatusBadge/StatusBadge";
import { useMe } from "@/features/auth/hooks/useMe";
import { ChatLauncher } from "@/features/chat/ChatLauncher/ChatLauncher";
import { useClaim } from "@/features/claims/hooks/useClaim";
import { useClaimReview } from "@/features/claims/hooks/useClaimReview";
import { formatDateTime } from "@/lib/format";

import { fieldValuesOf } from "../corrections";
import { DecisionForm } from "../DecisionForm/DecisionForm";
import { DocumentViewer } from "../DocumentViewer/DocumentViewer";
import { ExtractionPanel } from "../ExtractionPanel/ExtractionPanel";
import { useCorrections } from "../hooks/useCorrections";
import { useExtraction } from "../hooks/useExtraction";
import { useQueuePath } from "../queueReturnPath";
import { ProposalPanel } from "../ProposalPanel/ProposalPanel";

export function ReviewClaim() {
  const claimId = useSearchParams().get("id");
  if (!claimId) return <NotFoundNotice />;
  return <ReviewPanels claimId={claimId} />;
}

function ReviewPanels({ claimId }: { claimId: string }) {
  const claim = useClaim(claimId);
  const me = useMe();
  const router = useRouter();
  const queuePath = useQueuePath();
  const isOwnClaim = claim.data !== undefined && claim.data.employee_sub === me.data?.sub;

  useEffect(() => {
    if (isOwnClaim) router.replace(`/claims/view?id=${claimId}`);
  }, [isOwnClaim, claimId, router]);

  if (isOwnClaim) return <LoadingSpinner />;
  if (claim.data && !me.data) return <QueryState query={me}>{() => null}</QueryState>;

  return (
    <div className="flex flex-col gap-4 pb-16">
      <BackLink href={queuePath}>Review queue</BackLink>
      {claim.data ? (
        <div className="grid gap-6 lg:grid-cols-2">
          <div className="lg:sticky lg:top-4 lg:self-start">
            <DocumentViewer claim={claim.data} />
          </div>
          <div className="flex flex-col gap-6">
            <QueryState query={claim}>{(data) => <ClaimPanel claim={data} />}</QueryState>
            <ReviewWork key={claim.data.id} claim={claim.data} />
          </div>
        </div>
      ) : (
        <QueryState query={claim}>{() => null}</QueryState>
      )}
    </div>
  );
}

function ClaimPanel({ claim }: { claim: ClaimRead }) {
  return (
    <section className="flex flex-col gap-2">
      <div className="flex items-start justify-between gap-4">
        <h1 className="text-lg font-semibold whitespace-pre-wrap">{claim.purpose}</h1>
        <StatusBadge status={claim.status} />
      </div>
      <dl className="grid grid-cols-[max-content_1fr] gap-x-6 gap-y-1 text-sm">
        <dt className="text-muted-foreground">Submitted</dt>
        <dd>{formatDateTime(claim.submitted_at)}</dd>
        <dt className="text-muted-foreground">Attendees</dt>
        <dd>
          {claim.attendees.length === 0
            ? "—"
            : claim.attendees.map(({ name, company }) => `${name} (${company})`).join(", ")}
        </dd>
        <dt className="text-muted-foreground">Pre-approval</dt>
        <dd>{claim.preapproval_ref ?? "—"}</dd>
      </dl>
    </section>
  );
}

const DECIDED_STATUSES: readonly ClaimStatus[] = ["approved", "rejected", "needs_info"];

function isDecidable(claim: ClaimRead, rounds: ReviewRound[] | undefined) {
  const newest = rounds?.[0];
  return claim.status === "in_review" && Boolean(newest?.proposal) && !newest?.decision;
}

function ReviewWork({ claim }: { claim: ClaimRead }) {
  const extraction = useExtraction(claim.id);
  const review = useClaimReview(claim.id, claim.status);
  const rounds = review.data?.rounds;
  const editable = isDecidable(claim, rounds);
  const corrections = useCorrections({ extraction: extraction.data, rounds, editable });

  return (
    <>
      <QueryState query={extraction}>
        {(data) => (
          <ExtractionPanel
            extraction={data}
            correctedValues={corrections.values ?? fieldValuesOf(data)}
            problems={corrections.problems}
            editing={corrections.editing}
            canEdit={editable}
            onEditingChange={corrections.setEditing}
            onChange={corrections.changeField}
          />
        )}
      </QueryState>
      <ProposalPanel
        claim={claim}
        correctedSinceProposal={editable ? corrections.correctedSinceProposal : []}
      />
      <ChatLauncher claimId={claim.id} canAsk={editable} />
      <DecisionSection claim={claim} reviewQuery={review}>
        {(proposedDecision) => (
          <DecisionForm
            key={corrections.proposalId}
            claimId={claim.id}
            proposedDecision={proposedDecision}
            correctedFields={corrections.correctedFields}
            correctionsInvalid={corrections.isInvalid}
            onCorrectionsInvalid={() => corrections.setEditing(true)}
          />
        )}
      </DecisionSection>
    </>
  );
}

type DecisionSectionProps = {
  claim: ClaimRead;
  reviewQuery: ReturnType<typeof useClaimReview>;
  children: (proposedDecision: Decision | null) => ReactNode;
};

function DecisionSection({ claim, reviewQuery, children }: DecisionSectionProps) {
  if (DECIDED_STATUSES.includes(claim.status)) {
    return (
      <Alert>
        <AlertDescription className="flex items-center gap-2">
          This claim has already been decided: <StatusBadge status={claim.status} />
        </AlertDescription>
      </Alert>
    );
  }
  if (claim.status !== "in_review") return null;
  return (
    <QueryState query={reviewQuery}>
      {({ rounds }) => children(rounds[0]?.proposal?.decision ?? null)}
    </QueryState>
  );
}
