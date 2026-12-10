import React from "react"
import { MockedProvider } from "@apollo/client/testing"
import {
  fireEvent,
  render,
  screen,
  waitFor,
  within,
} from "@testing-library/react"
import { UserAccountView } from "../user-account-view"
import type { User } from "../../types/user-types"
import * as userQueries from "../../queries/user"
import { BrowserRouter } from "react-router-dom"

const baseUser: User = {
  id: "1",
  name: "John Doe",
  location: "Unknown",
  github: "",
  institution: "Unknown Institution",
  email: "john.doe@example.com",
  avatar: "https://dummyimage.com/200x200/000/fff",
  orcid: "0000-0000-0000-0000",
  links: [],
  admin: false,
  provider: "orcid",
  created: new Date("2025-05-20T14:50:32.424Z").toISOString(),
  lastSeen: new Date("2025-05-20T14:50:32.424Z").toISOString(),
  blocked: false,
  githubSynced: null,
}

const userMock = {
  request: {
    query: userQueries.GET_USER,
    variables: { userId: baseUser.id },
  },
  result: {
    data: {
      user: baseUser,
    },
  },
}

describe("<UserAccountView />", () => {
  it("should render the user details correctly", async () => {
    const mocks = [
      userMock,
      {
        request: {
          query: userQueries.UPDATE_USER,
          variables: {
            id: baseUser.id,
          },
        },
        result: {
          data: {
            updateUser: {
              id: baseUser.id,
              location: "Marin, CA",
              links: ["https://newlink.com"],
              institution: "New University",
            },
          },
        },
      },
    ]
    render(
      <BrowserRouter>
        <MockedProvider mocks={mocks} addTypename={false}>
          <UserAccountView orcidUser={baseUser} hasEdit={true} />
        </MockedProvider>
      </BrowserRouter>,
    )
    expect(screen.getByText("John Doe")).toBeInTheDocument()
    expect(screen.getByText("Name:")).toBeInTheDocument()
    expect(screen.getByText("Email:")).toBeInTheDocument()
    expect(screen.getByText("john.doe@example.com")).toBeInTheDocument()
    expect(screen.getByText("ORCID:")).toBeInTheDocument()
    expect(screen.getByText("0000-0000-0000-0000")).toBeInTheDocument()
    expect(screen.getByText("Link user data from GitHub")).toBeInTheDocument()
  })
  it("should render location with EditableContent and update", async () => {
    const mocks = [
      userMock,
      {
        request: {
          query: userQueries.UPDATE_USER,
          variables: {
            id: baseUser.id,
            location: "Marin, CA",
          },
        },
        result: {
          data: {
            updateUser: {
              id: baseUser.id,
              location: "Marin, CA",
              links: ["https://newlink.com"],
              institution: "New University",
            },
          },
        },
      },
    ]
    render(
      <BrowserRouter>
        <MockedProvider mocks={mocks} addTypename={false}>
          <UserAccountView orcidUser={baseUser} hasEdit={true} />
        </MockedProvider>
      </BrowserRouter>,
    )
    const locationSection = within(screen.getByTestId("location-section"))
    expect(screen.getByText("Location")).toBeInTheDocument()
    const editButton = locationSection.getByText("Edit")
    fireEvent.click(editButton)
    const textbox = locationSection.getByRole("textbox")
    fireEvent.change(textbox, { target: { value: "Marin, CA" } })
    const saveButton = locationSection.getByText("Save")
    fireEvent.click(saveButton)
    await waitFor(() => {
      expect(locationSection.getByText("Marin, CA")).toBeInTheDocument()
    })
  })

  it("should render institution with EditableContent and update", async () => {
    const mocks = [userMock, {
      request: {
        query: userQueries.UPDATE_USER,
        variables: {
          id: baseUser.id,
          institution: "New University",
        },
      },
      result: {
        data: {
          updateUser: {
            id: baseUser.id,
            location: "Marin, CA",
            links: ["https://newlink.com"],
            institution: "New University",
          },
        },
      },
    }]
    render(
      <BrowserRouter>
        <MockedProvider mocks={mocks} addTypename={false}>
          <UserAccountView orcidUser={baseUser} hasEdit={true} />
        </MockedProvider>,
      </BrowserRouter>,
    )
    const institutionSection = within(screen.getByTestId("institution-section"))
    expect(screen.getByText("Institution")).toBeInTheDocument()
    const editButton = institutionSection.getByText("Edit")
    fireEvent.click(editButton)
    const textbox = institutionSection.getByRole("textbox")
    fireEvent.change(textbox, { target: { value: "New University" } })
    const saveButton = institutionSection.getByText("Save")
    fireEvent.click(saveButton)
    await waitFor(() => {
      expect(institutionSection.getByText("New University")).toBeInTheDocument()
    })
  })

  it("should render links with EditableContent and handle valid URL input", async () => {
    const mocks = [userMock, {
      request: {
        query: userQueries.UPDATE_USER,
        variables: {
          id: baseUser.id,
          links: ["https://newlink.com"],
        },
      },
      result: {
        data: {
          updateUser: {
            id: baseUser.id,
            location: "Marin, CA",
            links: ["https://newlink.com"],
            institution: "New University",
          },
        },
      },
    }]
    render(
      <BrowserRouter>
        <MockedProvider mocks={mocks} addTypename={false}>
          <UserAccountView orcidUser={baseUser} hasEdit={true} />
        </MockedProvider>,
      </BrowserRouter>,
    )
    const linksSection = within(screen.getByTestId("links-section"))
    expect(screen.getByText("Links")).toBeInTheDocument()
    const editButton = linksSection.getByText("Edit")
    fireEvent.click(editButton)
    const textbox = linksSection.getByRole("textbox")
    fireEvent.change(textbox, { target: { value: "https://newlink.com" } })
    const saveButton = linksSection.getByText("Add")
    fireEvent.click(saveButton)
    await waitFor(() => {
      expect(linksSection.getByText("https://newlink.com")).toBeInTheDocument()
    })
  })

  it("should show an error message when invalid URL is entered in links section", async () => {
    const mocks = [{
      request: {
        query: userQueries.UPDATE_USER,
        variables: {
          id: baseUser.id,
          links: ["https://newlink.com"],
        },
      },
      result: {
        data: {
          updateUser: {
            id: baseUser.id,
            location: "Marin, CA",
            links: ["https://newlink.com"],
            institution: "New University",
          },
        },
      },
    }]
    render(
      <BrowserRouter>
        <MockedProvider mocks={mocks} addTypename={false}>
          <UserAccountView orcidUser={baseUser} hasEdit={true} />
        </MockedProvider>,
      </BrowserRouter>,
    )

    const linksSection = within(screen.getByTestId("links-section"))
    const editButton = linksSection.getByText("Edit")
    fireEvent.click(editButton)
    const textbox = linksSection.getByRole("textbox")
    fireEvent.change(textbox, { target: { value: "invalid-url" } })
    const saveButton = linksSection.getByText("Add")
    fireEvent.click(saveButton)
    await waitFor(() => {
      expect(
        linksSection.getByText(
          "Invalid URL format. Please start with http:// or https://",
        ),
      ).toBeInTheDocument()
    })
  })

  it("hides the Sync ORCID Works button when ORCID consent is not enabled", () => {
    for (const orcidConsent of [false, null, undefined]) {
      const { unmount } = render(
        <BrowserRouter>
          <MockedProvider mocks={[userMock]} addTypename={false}>
            <UserAccountView
              orcidUser={{ ...baseUser, orcidConsent }}
              hasEdit={true}
            />
          </MockedProvider>
        </BrowserRouter>,
      )
      expect(
        screen.queryByRole("button", { name: "Sync ORCID Works" }),
      ).not.toBeInTheDocument()
      unmount()
    }
  })

  it("shows the Sync ORCID Works button when consent is enabled and displays sync summary", async () => {
    const syncMock = {
      request: {
        query: userQueries.SYNC_ORCID_WORKS,
      },
      result: {
        data: {
          syncOrcidWorks: {
            orcid: baseUser.orcid,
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
      <BrowserRouter>
        <MockedProvider mocks={[userMock, syncMock]} addTypename={false}>
          <UserAccountView
            orcidUser={{ ...baseUser, orcidConsent: true }}
            hasEdit={true}
          />
        </MockedProvider>
      </BrowserRouter>,
    )

    const syncButton = screen.getByRole("button", { name: "Sync ORCID Works" })
    expect(syncButton).toBeInTheDocument()
    fireEvent.click(syncButton)

    await waitFor(() => {
      expect(screen.getByRole("status")).toHaveTextContent(
        "ORCID works synced: 1 added, 1 updated.",
      )
    })
  })

  it("displays an error alert when syncing ORCID works fails", async () => {
    const syncErrorMock = {
      request: {
        query: userQueries.SYNC_ORCID_WORKS,
      },
      error: new Error("ORCID authorization expired"),
    }

    render(
      <BrowserRouter>
        <MockedProvider mocks={[userMock, syncErrorMock]} addTypename={false}>
          <UserAccountView
            orcidUser={{ ...baseUser, orcidConsent: true }}
            hasEdit={true}
          />
        </MockedProvider>
      </BrowserRouter>,
    )

    fireEvent.click(screen.getByRole("button", { name: "Sync ORCID Works" }))

    await waitFor(() => {
      expect(screen.getByRole("alert")).toHaveTextContent(
        "ORCID authorization expired",
      )
    })
  })
})
