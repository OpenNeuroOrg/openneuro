import React, { useState } from "react"
import * as Sentry from "@sentry/react"
import { useMutation } from "@apollo/client"

import { Button } from "../../components/button/Button"
import { SYNC_ORCID_WORKS } from "../../queries/user"
import styles from "../scss/useraccountview.module.scss"

interface OrcidWorkSyncResult {
  datasetId: string
  snapshotTag: string | null
  putCode: string | null
  action: "created" | "updated" | "unchanged" | "skipped" | "error"
  reason: string | null
}

interface SyncOrcidWorksData {
  syncOrcidWorks: {
    orcid: string
    searchError: string | null
    works: OrcidWorkSyncResult[]
  }
}

const formatSyncSummary = (
  works: OrcidWorkSyncResult[],
  searchError: string | null,
): string => {
  const counts = {
    created: 0,
    updated: 0,
    unchanged: 0,
    error: 0,
  }
  for (const work of works) {
    if (work.action in counts) {
      counts[work.action as keyof typeof counts] += 1
    }
  }

  const parts: string[] = []
  if (counts.created > 0) parts.push(`${counts.created} added`)
  if (counts.updated > 0) parts.push(`${counts.updated} updated`)
  if (counts.unchanged > 0) parts.push(`${counts.unchanged} unchanged`)
  if (counts.error > 0) parts.push(`${counts.error} failed`)

  let message: string
  if (parts.length === 0) {
    message = "No eligible datasets found to sync to ORCID."
  } else if (
    counts.created === 0 && counts.updated === 0 && counts.error === 0
  ) {
    message = "ORCID works are already up to date."
  } else {
    message = `ORCID works synced: ${parts.join(", ")}.`
  }

  if (searchError) {
    message += ` Note: ${searchError}`
  }
  return message
}

export const OrcidSyncWorksButton: React.FC = () => {
  const [statusMessage, setStatusMessage] = useState<string | null>(null)
  const [errorMessage, setErrorMessage] = useState<string | null>(null)

  const [syncOrcidWorks, { loading }] = useMutation<SyncOrcidWorksData>(
    SYNC_ORCID_WORKS,
    {
      onCompleted: (data) => {
        setErrorMessage(null)
        setStatusMessage(
          formatSyncSummary(
            data.syncOrcidWorks.works,
            data.syncOrcidWorks.searchError,
          ),
        )
      },
      onError: (error) => {
        Sentry.captureException(error)
        setStatusMessage(null)
        setErrorMessage(
          error.message || "Failed to sync works to your ORCID record.",
        )
      },
    },
  )

  const handleSync = async () => {
    setStatusMessage(null)
    setErrorMessage(null)
    try {
      await syncOrcidWorks()
    } catch {
      // Handled by onError callback
    }
  }

  return (
    <div className={styles.orcidSyncWorks}>
      <Button
        size="small"
        secondary
        onClick={handleSync}
        label={loading ? "Syncing ORCID Works..." : "Sync ORCID Works"}
        disabled={loading}
      />
      {statusMessage && (
        <p role="status" aria-live="polite" className={styles.orcidSyncStatus}>
          {statusMessage}
        </p>
      )}
      {errorMessage && (
        <p role="alert" className={styles.orcidSyncError}>
          {errorMessage}
        </p>
      )}
    </div>
  )
}
