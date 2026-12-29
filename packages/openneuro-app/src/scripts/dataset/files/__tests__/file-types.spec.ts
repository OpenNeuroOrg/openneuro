import { isMesh, isNifti, isNwb, isSignal } from "../file-types"

describe("isNifti()", () => {
  it("detects nifti files", () => {
    expect(isNifti("sub-01/anat/sub-01_T1w.nii.gz")).toBeTruthy()
    expect(isNifti("dataset_description.json")).toBeFalsy()
  })
})
describe("isNwb()", () => {
  it("detects nwb/edf files", () => {
    expect(isNwb("eeg/sub-5_task-oa_eeg.edf")).toBeTruthy()
    expect(isNwb("eeg/sub-cbm009_task-protmap_eeg.edf")).toBeTruthy()
    expect(isNwb("sub-01/anat/sub-01_T1w.nii.gz")).toBeFalsy()
  })
})
describe("isMesh()", () => {
  it("detects surfaces but not the per-vertex data beside them", () => {
    expect(isMesh("sub-01:anat:sub-01_hemi-L_pial.surf.gii")).toBeTruthy()
    expect(isMesh("derivatives:freesurfer:sub-01:surf:lh.pial")).toBeTruthy()
    expect(isMesh("sub-01_hemi-L_bold.func.gii")).toBeFalsy()
    expect(isMesh("derivatives:freesurfer:sub-01:surf:lh.sulc")).toBeFalsy()
  })
})
describe("isSignal()", () => {
  it("separates single voxel spectra from volumes", () => {
    expect(isSignal("sub-01:mrs:sub-01_svs.nii.gz")).toBeTruthy()
    expect(isSignal("sub-01:func:sub-01_physio.tsv.gz")).toBeTruthy()
    expect(isSignal("sub-01:mrs:sub-01_mrsi.nii.gz")).toBeFalsy()
  })
})
