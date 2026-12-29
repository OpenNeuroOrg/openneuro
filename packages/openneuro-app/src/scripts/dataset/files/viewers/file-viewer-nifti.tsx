import React, { useEffect, useRef, useState } from "react"
import PropTypes from "prop-types"
import { NiiVue, SHOW_RENDER, SLICE_TYPE } from "@niivue/niivue"
import { isMesh, isSignal } from "../file-types"

const FileViewerNifti = ({
  imageUrl,
  path,
}: {
  imageUrl: string
  path: string
}): React.ReactElement => {
  const canvas = useRef()
  const [failed, setFailed] = useState(false)
  useEffect(() => {
    setFailed(false)
    const nv = new NiiVue({
      isDragDropEnabled: false,
      isViewModeHotKeyEnabled: true, // press the "v" key to cycle through views (axial, coronal, sagittal, 3D, etc.)
      isFrameHotKeyEnabled: true,
      isKeyboardShortcutEnabled: true,
      isGraphVisible: true,
      graphPosition: "multiplanar", // draw the time series graph in the tile usually reserved for the 3D render
      showRender: SHOW_RENDER.ALWAYS, // without a graph, always show the 3D render
    }) /* eslint-disable-next-line @typescript-eslint/no-explicit-any */
    ;(window as any).niivue = nv
    nv.attachToCanvas(canvas.current)
    if (isMesh(path)) nv.sliceType = SLICE_TYPE.RENDER
    const loading = isMesh(path)
      ? nv.loadMeshes([{ url: imageUrl }])
      : isSignal(path)
      ? nv.loadSignals([{ url: imageUrl }])
      : nv.loadVolumes([{ url: imageUrl, limitFrames4D: 5 }])
    loading.catch(() => {
      if (!nv.isDestroyed) setFailed(true)
    })
    // Notes:
    // 1.   If an image only has one volume, the timeseries graph will not be visible.
    //      The 3D render will be placed in the graph tile instead.
    // 2.   Users can navigate volumes forward and backward in the series using the left and right arrow keys on desktop devices
    // 3.   On touch screens, users can tap on the timeseries graph to jump to a volume index
    // 4.   Users can load all volumes by clicking on the "..." displayed on the timeseries graph
    return () => nv.destroy()
  }, [imageUrl, path])

  const height = 800 / window.devicePixelRatio // 800 device pixels
  return (
    <>
      {failed && (
        <div className="file-viewer-fallback">
          This file must be downloaded to view it.
        </div>
      )}
      <canvas
        ref={canvas}
        style={{ display: failed ? "none" : "block", width: "100%", height }}
      />
    </>
  )
}

FileViewerNifti.propTypes = {
  imageUrl: PropTypes.string,
  path: PropTypes.string,
}

export default FileViewerNifti
