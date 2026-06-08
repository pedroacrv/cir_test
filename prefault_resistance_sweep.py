# -*- coding: utf-8 -*-
"""
CIR Pre-Fault Resistance Sweep
==============================
For each bus in buses.csv, applies a 3LG bus fault and sweeps the fault
resistance Z=[R, 0] from 0 to 10 ohms in 0.1 ohm steps. Captures the
pre-fault PU voltage and the phase A fault current at every step, and the
Thevenin equivalent at R=0. Produces a single twin-axis plot.
"""

import os
import sys
import glob
import csv
import numpy as np
import matplotlib.pyplot as plt

olxpath = 'C:\\Program Files (x86)\\ASPEN\\1LPFv15'
sys.path.append(olxpath)
sys.path.append(olxpath + '\\OlxAPI\\python')
import OlxObj
import OlxAPI

# -----------------------------------------------------------------------------
# Config
# -----------------------------------------------------------------------------
R_START = 0.0
R_STOP  = 10.0
R_STEP  = 0.1

BUS_CSV   = 'buses.csv'
PLOT_PNG  = 'prefault_sweep.png'
LINESTYLES = ['-', '--', ':', '-.']        # solid for bus 1, then dashed, dotted, dash-dot
V_COLOR   = 'tab:blue'
I_COLOR   = 'tab:red'


# -----------------------------------------------------------------------------
# Functions
# -----------------------------------------------------------------------------
def open_olr(fp):
    """Open the most-recently-modified .OLR file in the working directory."""
    olr_files = glob.glob(os.path.join(fp, '*.OLR')) + glob.glob(os.path.join(fp, '*.olr'))
    if not olr_files:
        raise FileNotFoundError('No .OLR file found in ' + fp)
    case_path = max(olr_files, key=os.path.getmtime)
    OlxObj.OLCase.open(case_path, readonly=1)
    OlxObj.OLCase.setSystemParams({'fSmallX': '0.0002'})
    OlxObj.OLCase.setSystemParams({'nPrefaultV': 0, 'nGenILimitOption': 1})
    print('Oneliner case opened: ' + case_path)
    print('Build version: ' + str(OlxAPI.BuildNumber()))
    return case_path


def read_bus_csv(fp):
    """Parse buses.csv. Col 1 = bus name, col 2 = kV. Header row optional."""
    path = os.path.join(fp, BUS_CSV)
    if not os.path.isfile(path):
        raise FileNotFoundError(
            'Could not find ' + path + '\n'
            'Expected CSV with two columns: <bus name>, <kV>'
        )
    bus_list = []
    with open(path, 'r', newline='') as f:
        for row in csv.reader(f):
            if not row or not row[0].strip():
                continue
            try:
                kv = float(row[1])
            except (ValueError, IndexError):
                continue                                  # skip header / malformed row
            bus_list.append((row[0].strip(), kv))
    if not bus_list:
        raise ValueError('No buses parsed from ' + path)
    print('Bus list:')
    for name, kv in bus_list:
        print('  - {} @ {} kV'.format(name, kv))
    return bus_list


def sweep_bus(bus_name, bus_kv, r_vals):
    """
    Sweep fault resistance for one bus.

    Returns:
        vpu_mag : ndarray of pre-fault voltage magnitude in pu
        vpu_ang : ndarray of pre-fault voltage angle in degrees
        ia_mag  : ndarray of phase A fault current magnitude in amps
        thev    : [Z1, Z2, Z0] Thevenin from the R=0 case
    """
    bus = OlxObj.OLCase.findBUS(bus_name, bus_kv)
    if bus is None:
        raise RuntimeError('Bus not found: ' + bus_name + ' @ ' + str(bus_kv) + ' kV')

    n = len(r_vals)
    vpu_mag = np.zeros(n)
    vpu_ang = np.zeros(n)
    ia_mag  = np.zeros(n)
    thev    = None

    for i, r in enumerate(r_vals):
        fs = OlxObj.SPEC_FLT.Classical(
            obj=bus, fltApp='BUS', fltConn='3LG',
            Z=[float(r), 0.0], outage=None,
        )
        OlxObj.OLCase.simulateFault(fs, 1)                  # clearPrev = 1
        res = OlxObj.FltSimResult[-1]

        v_pre = res.preVoltagePU(bus)
        vpu_mag[i] = abs(v_pre)
        vpu_ang[i] = np.degrees(np.angle(v_pre))

        i_abc = res.current()
        ia_mag[i] = abs(i_abc[0])

        if r == 0.0:                                        # Z = [0, 0]
            thev = res.Thevenin

    return vpu_mag, vpu_ang, ia_mag, thev


def plot_results(r_vals, results, fp):
    """Single figure: voltage on left Y, |Ia| on right Y, linestyle per bus."""
    fig, ax_v = plt.subplots(figsize=(11, 6.5))
    ax_i = ax_v.twinx()

    for idx, (name, kv, vmag, _vang, ia, _thev) in enumerate(results):
        ls = LINESTYLES[idx % len(LINESTYLES)]
        label_bus = '{} {} kV'.format(name, kv)
        ax_v.plot(r_vals, vmag, linestyle=ls, color=V_COLOR, linewidth=1.8,
                  label='|V|pu - ' + label_bus)
        ax_i.plot(r_vals, ia,   linestyle=ls, color=I_COLOR, linewidth=1.8,
                  label='|Ia| - ' + label_bus)

    ax_v.set_xlabel('Fault Resistance R [ohm]')
    ax_v.set_ylabel('Pre-Fault Voltage [pu]', color=V_COLOR)
    ax_i.set_ylabel('Phase A Fault Current [A]', color=I_COLOR)
    ax_v.tick_params(axis='y', labelcolor=V_COLOR)
    ax_i.tick_params(axis='y', labelcolor=I_COLOR)
    ax_v.set_xlim(r_vals[0], r_vals[-1])
    ax_v.grid(True, alpha=0.3)

    h1, l1 = ax_v.get_legend_handles_labels()
    h2, l2 = ax_i.get_legend_handles_labels()
    ax_v.legend(h1 + h2, l1 + l2, loc='best', fontsize=9, framealpha=0.9)

    plt.title('Pre-Fault Voltage & Phase-A Fault Current vs Fault Resistance (3LG)')
    fig.tight_layout()
    out_path = os.path.join(fp, PLOT_PNG)
    fig.savefig(out_path, dpi=150)
    print('Plot saved: ' + out_path)
    plt.show()


# -----------------------------------------------------------------------------
# Main
# -----------------------------------------------------------------------------
if __name__ == '__main__':
    fp = os.getcwd()
    open_olr(fp)
    bus_list = read_bus_csv(fp)

    r_vals = np.round(np.arange(R_START, R_STOP + R_STEP / 2, R_STEP), 4)

    results = []
    for name, kv in bus_list:
        print('-' * 60)
        print('Sweeping {} @ {} kV  ({} fault simulations)'.format(name, kv, len(r_vals)))
        vmag, vang, ia, thev = sweep_bus(name, kv, r_vals)
        results.append((name, kv, vmag, vang, ia, thev))
        print('  Thevenin @ R=0:')
        print('    Z1 = {:.5f} + j{:.5f} ohm'.format(thev[0].real, thev[0].imag))
        print('    Z2 = {:.5f} + j{:.5f} ohm'.format(thev[1].real, thev[1].imag))
        print('    Z0 = {:.5f} + j{:.5f} ohm'.format(thev[2].real, thev[2].imag))

    # Export Thevenin values to CSV
    thev_csv = os.path.join(fp, 'thevenin_results.csv')
    with open(thev_csv, 'w', newline='') as f:
        writer = csv.writer(f)
        writer.writerow(['Bus Name', 'kV', 'Z1_R [ohm]', 'Z1_X [ohm]', 'Z2_R [ohm]', 'Z2_X [ohm]', 'Z0_R [ohm]', 'Z0_X [ohm]'])
        for name, kv, _vmag, _vang, _ia, thev in results:
            writer.writerow([name, kv,
                             round(thev[0].real, 5), round(thev[0].imag, 5),
                             round(thev[1].real, 5), round(thev[1].imag, 5),
                             round(thev[2].real, 5), round(thev[2].imag, 5)])
    print('Thevenin CSV saved: ' + thev_csv)

    plot_results(r_vals, results, fp)

    OlxObj.OLCase.close()
    print('Oneliner case closed')
