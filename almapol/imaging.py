####################### SELF CAL. CYCLE ########################################
import os
import glob
import shutil
import numpy as np


def mkimage(msname, imgname, mask=None, datacolumn='data', savemodel='modelcolumn', parallel=False):
    # Serial tclean: parallel=True gave a blank PSF (zero Briggs imaging weights).
    # datacolumn='data': every MS in this loop is a split, so the data to image
    # is always in the DATA column.
    tclean(msname,
           imagename=imgname,
           cell=str(mycell) + 'arcsec',
           imsize=[512, 512],
           deconvolver='clarkstokes',
           stokes='IQUV',
           interactive=True,
           weighting='briggs',
           robust=0,
           datacolumn=datacolumn,
           niter=1000,
           pbcor=True,
           parallel=parallel,
           mask=mask,
           savemodel=savemodel)


# FILL THESE VALUES IN HERE!!!
main_vis = 'VIS-TO-SPLIT'
target = "TARGET-FIELD"
refant = 'REFANT'
img_root = target + "-img"
vis_root = 'vis-selfcal'
split_from_main = True
clean_start = True   # delete old selfcal MSs, images and caltables before splitting

# Remove products from earlier runs (mstransform will not overwrite an existing MS).
# rmtables closes CASA's cached handles before deleting; deleting a table that is
# still open leaves .nfs* files behind on NFS, so the directory can't be removed.
if split_from_main and clean_start:
    for tool in (tb, msmd):
        try:
            tool.close()
        except Exception:
            pass
    old = (glob.glob(f'{vis_root}-p*.ms') + glob.glob(f'{img_root}-p*')
           + glob.glob(f'{target}.scal.*'))
    for f in old:
        print(f"Removing {f}")
        if os.path.isdir(f):
            rmtables(f)
            if os.path.exists(f):   # non-table dirs (e.g. .workdirectory) or leftovers
                shutil.rmtree(f, ignore_errors=True)
        else:
            os.remove(f)
    leftovers = [f for f in old if os.path.exists(f)]
    if leftovers:
        raise RuntimeError("Could not remove (still open in this or another process?): "
                           f"{leftovers}. Restart CASA and run again.")

# Split off main calibrated ms file to apply selfcal
if split_from_main:
    r = 0
    mstransform(vis=main_vis, field=target, spw='', datacolumn='data',
                outputvis=f'{vis_root}-p{r}.ms')

# Calculate cellsize
tb.open(main_vis)
uvw = tb.getcol('UVW')
B_max = np.max(np.sqrt(uvw[0]**2 + uvw[1]**2 + uvw[2]**2))
tb.close()
tb.open(main_vis + '/SPECTRAL_WINDOW/')
nu_max = np.mean(tb.getcol('REF_FREQUENCY'))
tb.close()
mycell = ((3.e8 / nu_max) / B_max) * (180. / np.pi) * 3600. / 8.

# Calculate number of antennas
tb.open(f'{main_vis}/ANTENNA')
Nant = tb.nrows()
tb.close()

# Calculate on-source integration time: number of distinct timestamps on the
# target times the integration interval (excludes gaps between scans).
msmd.open(main_vis)
field = msmd.fieldsforintent('OBSERVE_TARGET#ON_SOURCE')
t_stamps = np.unique(msmd.timesforfield(field[0]))
msmd.close()
dt = np.median(np.diff(t_stamps))
total_time = len(t_stamps) * dt
print(f"On-source time: {total_time:.1f} s (integration {dt:.2f} s), Nant = {Nant}")


def compute_min_sol_int(r, t_int=None, Nant=Nant):
    """Minimum solution interval from the round-r image.

    Peak from the Stokes I .image; rms from the whole Stokes I .residual using
    a robust estimator (1.4826 * median absolute deviation), so no off-source
    box is needed and pixels masked by pblimit are ignored.
    """
    if t_int is None:
        t_int = total_time
    img = f'{img_root}-p{r}'

    peak = imstat(imagename=f'{img}.image', stokes='I')['max']
    res = imstat(imagename=f'{img}.residual', stokes='I')
    if len(peak) == 0 or len(res['medabsdevmed']) == 0:
        raise RuntimeError(f"imstat found no valid pixels in {img}; check the image mask")

    peak = peak[0]
    rms = 1.4826 * res['medabsdevmed'][0]
    print(f"peak = {peak:.4g} Jy/beam, rms = {rms:.4g} Jy/beam, S/N = {peak / rms:.1f}")
    return t_int * (3 * rms * np.sqrt(Nant - 3) / peak)**2


def apply_and_split(msname, caltable, r):
    """Apply a selfcal table to msname and split the corrected data to round r."""
    flagmanager(vis=msname, mode='save', versionname=f'before_selfcal_{r}')
    print(f"Running applycal on {msname} \n")
    applycal(vis=msname, field='', gaintable=caltable, gainfield='',
             applymode='calflag', interp=['linear'], calwt=False, parang=False)
    new_msname = f'{vis_root}-p{r}.ms'
    print(f"Splitting corrected data from {msname} to {new_msname} \n")
    mstransform(vis=msname, field='', spw='', datacolumn='corrected', outputvis=new_msname)
    return new_msname


def selfcal(msname, r=0):
    print(f"Running tclean on {msname} \n")
    if r == 0:
        mkimage(msname, f'{img_root}-p{r}', mask=None)
    else:
        mkimage(msname, f'{img_root}-p{r}', mask=f'{img_root}-p{r-1}.mask')

    while True:
        # Limit comes from the image just made (round r), before incrementing
        print(f"NOTE: Solution interval must satisfy t_sol > {compute_min_sol_int(r):.1f} s")
        r += 1
        solint = input("Enter solution interval (ex. 30s,4min...): ")
        print()
        calmode = input("Enter calmode type ('p' for phase only, 'ap' for amp+phase): ")
        print()
        if calmode == 'p':
            solnorm = False
        elif calmode == 'ap':
            solnorm = True
        else:
            raise Exception("Invalid input, please enter 'p' or 'ap'")

        caltable = f'{target}.scal.{r}{calmode}'
        print(f"Running gaincal on {msname} \n")
        gaincal(vis=msname, caltable=caltable, solint=str(solint), refantmode='strict',
                refant=refant, minsnr=3, combine='scan', gaintype='T',
                calmode=calmode, solnorm=solnorm)

        plotms(caltable, xaxis='time', yaxis='phase', gridrows=3, gridcols=3,
               iteraxis='antenna', coloraxis='spw', plotrange=[0, 0, -180, 180])
        if calmode == 'ap':
            input("Check the phase plots, then press Enter to see amplitudes...")
            plotms(caltable, xaxis='time', yaxis='amp', gridrows=3, gridcols=3,
                   iteraxis='antenna', coloraxis='spw')

        user_input = input("Enter 'good' to applycal+split and continue, "
                           "'bad' to rerun gaincal, or 'done' to stop: ").strip().lower()

        if user_input == "good":
            new_msname = apply_and_split(msname, caltable, r)
            selfcal(new_msname, r=r)
            break

        elif user_input == "bad":
            print("Rerunning gaincal for a different solution interval")
            shutil.rmtree(caltable, ignore_errors=True)
            r -= 1
            continue

        elif user_input == "done":
            apply_and_split(msname, caltable, r)
            print("Finished selfcal")
            break

        else:
            raise Exception("Invalid input, please enter 'good', 'bad', or 'done'.")
