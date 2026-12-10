import React from "react"
import { MockedProvider } from "@apollo/client/testing"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { OrcidSyncWorksButton } from "../components/orcid-sync-works-button"
import { SYNC_ORCID_WORKS } from "../../queries/user"

describe("OrcidSyncWorksButton", () => {
  it("syncs ORCID works and shows a summary of changes", async () => {
    const syncMock = {
      request: {
        query: SYNC_ORCID_WORKS,
      },
      result: {
        data: {
          syncOrcidWorks: {
            orcid: "0000-0000-0000-0000",
            searchError: null,
            works: [
              {
                datasetId: "ds000001",
                snapshotTag: "1.0.0",
                putCode: "123",
                action: "created",
                reason: null,
              },
              {
                datasetId: "ds000002",
                snapshotTag: "2.0.0",
                putCode: "456",
                action: "updated",
                reason: null,
              },
            ],
          },
        },
      },
    }

    render(
      <MockedProvider mocks={[syncMock]} addTypename={false}>
        <OrcidSyncWorksButton />
      </MockedProvider>,
    )

    const button = screen.getByRole("button", { name: "Sync ORCID Works" })
    fireEvent.click(button)

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent(
        "ORCID works synced: 1 added, 1 updated.",
      )
    })
  })

  it("reports when ORCID works are already up to date", async () => {
    const syncMock = {
      request: {
        query: SYNC_ORCID_WORKS,
      },
      result: {
        data: {
          syncOrcidWorks: {
            orcid: "0000-0000-0000-0000",
            searchError: null,
            works: [
              {
                datasetId: "ds000001",
                snapshotTag: "1.0.0",
                putCode: "123",
                action: "unchanged",
                reason: null,
              },
            ],
          },
        },
      },
    }

    render(
      <MockedProvider mocks={[syncMock]} addTypename={false}>
        <OrcidSyncWorksButton />
      </MockedProvider>,
    )

    fireEvent.click(screen.getByRole("button", { name: "Sync ORCID Works" }))

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent(
        "ORCID works are already up to date.",
      )
    })
  })

  it("shows an error alert when the mutation fails", async () => {
    const syncErrorMock = {
      request: {
        query: SYNC_ORCID_WORKS,
      },
      error: new Error("ORCID authorization expired"),
    }

    render(
      <MockedProvider mocks={[syncErrorMock]} addTypename={false}>
        <OrcidSyncWorksButton />
      </MockedProvider>,
    )

    fireEvent.click(screen.getByRole("button", { name: "Sync ORCID Works" }))

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "ORCID authorization expired",
      )
    })
  })
})
