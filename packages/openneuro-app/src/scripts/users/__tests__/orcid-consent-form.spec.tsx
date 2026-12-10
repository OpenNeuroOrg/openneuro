import { vi } from "vitest"
import React from "react"
import { fireEvent, render, screen, waitFor } from "@testing-library/react"
import { MockedProvider } from "@apollo/client/testing"
import type { MockedResponse } from "@apollo/client/testing"
import {
  OrcidConsentForm,
  type OrcidConsentFormProps,
} from "../components/orcid-consent-form"
import { GET_USER, UPDATE_USER } from "../../queries/user"

// Mock RadioGroup component
vi.mock("../../components/radio/RadioGroup", () => ({
  RadioGroup: vi.fn((
    { name, radioArr, selected, setSelected, additionalText },
  ) => (
    <div data-testid={`mock-radio-group-${name}`}>
      {radioArr.map((item) => (
        <label key={item.value}>
          <input
            type="radio"
            name={name}
            value={item.value}
            checked={selected === item.value}
            onChange={(e) => setSelected(e.target.value)}
            data-testid={`radio-${item.value}`}
          />
          {item.label}
        </label>
      ))}
      {additionalText && (
        <p data-testid="radio-additional-text">{additionalText}</p>
      )}
    </div>
  )),
}))

describe("OrcidConsentForm", () => {
  const mockUserId = "test-user-id-123"
  const mockOnConsentUpdated = vi.fn()
  const mockConsoleWarn = vi.spyOn(console, "warn").mockImplementation(() => {})

  // Mock Apollo Client's useMutation for UPDATE_USER
  const mockUpdateUserMutation = {
    request: {
      query: UPDATE_USER,
      variables: { id: mockUserId, orcidConsent: true },
    },
    result: {
      data: {
        updateUser: {
          id: mockUserId,
          location: null,
          links: [],
          institution: null,
          orcidConsent: true,
          __typename: "User",
        },
      },
    },
  }

  const mockUpdateUserMutationFalse = {
    request: {
      query: UPDATE_USER,
      variables: { id: mockUserId, orcidConsent: false },
    },
    result: {
      data: {
        updateUser: {
          id: mockUserId,
          location: null,
          links: [],
          institution: null,
          orcidConsent: false,
          __typename: "User",
        },
      },
    },
  }

  // Mock GET_USER for refetchQueries
  const mockGetUserQueryTrue = {
    request: {
      query: GET_USER,
      variables: { userId: mockUserId },
    },
    result: {
      data: {
        user: {
          id: mockUserId,
          name: "Test User",
          email: "test@example.com",
          orcidConsent: true,
          __typename: "User",
        },
      },
    },
  }
  const mockGetUserQueryFalse = {
    request: {
      query: GET_USER,
      variables: { userId: mockUserId },
    },
    result: {
      data: {
        user: {
          id: mockUserId,
          name: "Test User",
          email: "test@example.com",
          orcidConsent: false,
          __typename: "User",
        },
      },
    },
  }
  const mockGetUserQueryNull = {
    request: {
      query: GET_USER,
      variables: { userId: mockUserId },
    },
    result: {
      data: {
        user: {
          id: mockUserId,
          name: "Test User",
          email: "test@example.com",
          orcidConsent: null,
          __typename: "User",
        },
      },
    },
  }

  beforeEach(() => {
    vi.clearAllMocks()
    mockConsoleWarn.mockClear()
  })

  afterAll(() => {
    mockConsoleWarn.mockRestore()
  })

  const renderComponent = (
    props: Partial<OrcidConsentFormProps> = {},
    mocks: MockedResponse[] = [],
  ) => {
    const defaultProps: OrcidConsentFormProps = {
      userId: mockUserId,
      initialOrcidConsent: null,
      onConsentUpdated: mockOnConsentUpdated,
    }
    // Combine component-specific mocks with any test-specific mocks
    const combinedMocks = [
      mockUpdateUserMutation,
      mockUpdateUserMutationFalse,
      mockGetUserQueryTrue,
      mockGetUserQueryFalse,
      mockGetUserQueryNull,
      ...mocks,
    ]

    return render(
      <MockedProvider mocks={combinedMocks} addTypename={false}>
        <OrcidConsentForm {...defaultProps} {...props} />
      </MockedProvider>,
    )
  }

  it("renders correctly with initial null consent", () => {
    renderComponent({ initialOrcidConsent: null })
    expect(screen.getByTestId("mock-radio-group-orcidConsent-modal"))
      .toBeInTheDocument()
    expect(screen.getByTestId("radio-true")).not.toBeChecked()
    expect(screen.getByTestId("radio-false")).not.toBeChecked()
  })

  it("executes the mutation immediately when a radio option is selected (from initial null)", async () => {
    renderComponent({ initialOrcidConsent: null })
    fireEvent.click(screen.getByTestId("radio-true"))
    await waitFor(() => {
      expect(screen.getByTestId("radio-true")).toBeChecked()
      expect(mockOnConsentUpdated).toHaveBeenCalledWith(true)
    })
  })

  it("updates consent immediately on radio click and reflects prop updates", async () => {
    // Scenario 1: Change from initial `false` to `true`
    const { rerender } = renderComponent({ initialOrcidConsent: false })
    expect(screen.getByTestId("radio-false")).toBeChecked()

    fireEvent.click(screen.getByTestId("radio-true"))
    await waitFor(() => {
      expect(mockOnConsentUpdated).toHaveBeenCalledWith(true)
    })

    rerender(
      <MockedProvider mocks={[mockGetUserQueryTrue]} addTypename={false}>
        <OrcidConsentForm
          userId={mockUserId}
          initialOrcidConsent={true}
          onConsentUpdated={mockOnConsentUpdated}
        />
      </MockedProvider>,
    )
    await waitFor(() => {
      expect(screen.getByTestId("radio-true")).toBeChecked()
      expect(screen.getByTestId("radio-false")).not.toBeChecked()
    })

    // Scenario 2: Change from initial `true` to `false`
    mockOnConsentUpdated.mockClear()
    rerender(
      <MockedProvider
        mocks={[mockUpdateUserMutationFalse, mockGetUserQueryFalse]}
        addTypename={false}
      >
        <OrcidConsentForm
          userId={mockUserId}
          initialOrcidConsent={true}
          onConsentUpdated={mockOnConsentUpdated}
        />
      </MockedProvider>,
    )
    await waitFor(() => {
      expect(screen.getByTestId("radio-true")).toBeChecked()
    })

    fireEvent.click(screen.getByTestId("radio-false"))
    await waitFor(() => {
      expect(mockOnConsentUpdated).toHaveBeenCalledWith(false)
    })

    rerender(
      <MockedProvider mocks={[mockGetUserQueryFalse]} addTypename={false}>
        <OrcidConsentForm
          userId={mockUserId}
          initialOrcidConsent={false}
          onConsentUpdated={mockOnConsentUpdated}
        />
      </MockedProvider>,
    )
    await waitFor(() => {
      expect(screen.getByTestId("radio-false")).toBeChecked()
      expect(screen.getByTestId("radio-true")).not.toBeChecked()
    })
  })
})
