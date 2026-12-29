export function isNifti(path) {
  return path.endsWith(".nii.gz") ||
    path.endsWith(".nii") ||
    path.endsWith(".mgh") ||
    path.endsWith(".mgz")
}

export function isNwb(path) {
  return path.endsWith(".edf") || path.endsWith(".nwb")
}

/** Surfaces (GIfTI, FreeSurfer) and tractography streamlines */
export function isMesh(path) {
  return /\.(surf\.gii|pial|white|inflated|sphere|smoothwm|tck|trk)$/.test(path)
}

/** Single voxel spectroscopy and physiological recordings */
export function isSignal(path) {
  return /_(svs\.nii(\.gz)?|physio\.tsv\.gz)$/.test(path)
}
