import React from "react"
import PropTypes from "prop-types"
import { gql } from "@apollo/client"
import { Mutation } from "@apollo/client/react/components"
import { useNavigate } from "react-router-dom"
import { toast } from "react-toastify"
import ToastContent from "../../common/partials/toast-content"
import { datasetCacheId } from "./cache-id.js"
import { Button } from "../../components/button/Button"

export const PUBLISH_DATASET = gql`
  mutation publishDataset($datasetId: ID!) {
    publishDataset(datasetId: $datasetId)
  }
`

const DATASET_PUBLISHED = gql`
  fragment DatasetPublished on Dataset {
    id
    public
  }
`

const PublishDataset = ({ datasetId }) => {
  const navigate = useNavigate()
  return (
    <Mutation
      mutation={PUBLISH_DATASET}
      update={(cache) => {
        cache.writeFragment({
          id: datasetCacheId(datasetId),
          fragment: DATASET_PUBLISHED,
          data: {
            __typename: "Dataset",
            id: datasetId,
            public: true,
          },
        })
      }}
      onCompleted={() => navigate(`/datasets/${datasetId}`)}
      onError={(err) =>
        toast.error(
          <ToastContent title="Dataset not published" body={err.message} />,
        )}
    >
      {(publishDataset) => (
        <Button
          primary={true}
          size="small"
          label="Publish"
          onClick={() => publishDataset({ variables: { datasetId } })}
        />
      )}
    </Mutation>
  )
}

PublishDataset.propTypes = {
  datasetId: PropTypes.string,
  history: PropTypes.object,
}

export default PublishDataset
