import React from "react"
import { fireEvent, render, screen } from "@testing-library/react"
import { MockedProvider } from "@apollo/client/testing"
import type { MockedResponse } from "@apollo/client/testing"
import { MemoryRouter, Route, Routes } from "react-router-dom"
import { ToastContainer } from "react-toastify"
import { GraphQLError } from "graphql"
import PublishDataset, { PUBLISH_DATASET } from "../publish.jsx"

const datasetId = "ds001"
const request = { query: PUBLISH_DATASET, variables: { datasetId } }

const clickPublish = (mock: MockedResponse) => {
  render(
    <MemoryRouter initialEntries={[`/datasets/${datasetId}/publish`]}>
      <MockedProvider mocks={[mock]}>
        <Routes>
          <Route
            path="/datasets/:datasetId/publish"
            element={<PublishDataset datasetId={datasetId} />}
          />
          <Route path="/datasets/:datasetId" element={<p>Dataset page</p>} />
        </Routes>
      </MockedProvider>
      <ToastContainer />
    </MemoryRouter>,
  )
  fireEvent.click(screen.getByRole("button", { name: "Publish" }))
}

describe("PublishDataset mutation", () => {
  it("opens the dataset page after publishing", async () => {
    clickPublish({ request, result: { data: { publishDataset: true } } })
    expect(await screen.findByText("Dataset page")).toBeInTheDocument()
  })
  it("shows the error and stays on the page if publishing fails", async () => {
    const message = "Connect an email to make contributions to OpenNeuro."
    clickPublish({ request, result: { errors: [new GraphQLError(message)] } })
    expect(await screen.findByText(message)).toBeInTheDocument()
    expect(screen.queryByText("Dataset page")).not.toBeInTheDocument()
  })
})
