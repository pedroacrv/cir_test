# -*- coding: utf-8 -*-
"""
Created on Fri Nov  1 07:39:36 2024

@author: Pedro Carvalho - U615205
"""

# -*- coding: utf-8 -*-
# import olxapi
from openpyxl import load_workbook
import pandas as pd
import numpy as np
import csv
import time
import os,sys
olxpath = 'C:\\Program Files (x86)\\ASPEN\\1LPFv15'
sys.path.append(olxpath)
sys.path.append(olxpath + '\\OlxAPI\\python')
import OlxObj, OlxAPI
from OlxAPILib import getParaSys,  getBusEquipmentData, getRemoteTerminals, fullBranchName, fullBusName, getEquipmentData, linez, lineComponents_0


##############################################################################  
# Functions
##############################################################################  

def get_buses(fp, bus_name, bus_kv, cesir_num, no_eor = False):    
    start_time = time.time()
    # Get the substation bus
    sub_bus = OlxObj.OLCase.findBUS(bus_name, bus_kv)
    eor_is_pcc = no_eor
    if eor_is_pcc:
        # Find PCC bus
        pcc_bus = OlxObj.OLCase.findBUS('PCC/EOR', bus_kv )
        eor_bus = pcc_bus
        
    else:
        # Find PCC bus
        pcc_bus = OlxObj.OLCase.findBUS('PCC', bus_kv )
        
        # Find EOR bus
        eor_bus = OlxObj.OLCase.findBUS('EOR', bus_kv ) 
     
    # Reading the substation thevenin values
    # Add the ckt of study to the outage list
    ckt_outage = OlxObj.OUTAGE(option='ALL')  
    line_lst = sub_bus.LINE
    for ln in line_lst:
        # Look up for existing tags
        exist_tags = ln.getData('TAGS')
        if (str(cesir_num) in exist_tags):
            ckt_outage.add_outageLst(ln)      
     
    #Add the XFMR's modeled for this impact study to the outage list
    tr_lst = OlxObj.OLCase.XFMR
    for tr in tr_lst:
        # Look up for existing tags
        exist_tags = tr.getData('TAGS')  
        if (str(cesir_num) in exist_tags):
            ckt_outage.add_outageLst(tr)
    
    #Add the Shunt element(s) modeled for this impact study to the shunt list
    # Unfortunately, the OlxObj outage does not suppor SHUNT elements on its list                  
    out_shunt(2, cesir_num)                                          # outage the shunt elem   
    
    # Fault configuration
    ft_thev = OlxObj.SPEC_FLT.Classical(obj=sub_bus,fltApp='BUS',fltConn= '3LG',Z=[0.0,0.0], outage=ckt_outage) 
    OlxObj.OLCase.simulateFault(ft_thev,0)       
    bus_thev = OlxObj.FltSimResult[-1].Thevenin
    
    # Reset shunt flag status
    out_shunt(1, cesir_num) 

    # Update log
    msg = 'identify the area of study'
    update_log(time.time() - start_time, msg, fp)

    # Write results to a csv file
    # res_fstr = 'CESIR_' + str(cesir_num) + '_Thevenin' +'.csv'
    res_fstr = fp + '//CESIR_' + str(cesir_num) + '//Thevenin' +'.csv'
    with open(res_fstr, 'w', newline='') as csvfile:
        header = ['Values', 'R [ohms]', 'X [ohms] ']
        res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
        # Write Thevenin impedance data
        res_writer.writeheader()
        z1_dict= {   'Values'     : 'Z1' ,
                    'R [ohms]'  : str(round(bus_thev[0].real, 5)) ,
                    'X [ohms] ' : str(round(bus_thev[0].imag, 5))                      
                }
        res_writer.writerow(z1_dict)
        
        z0_dict= {   'Values'     : 'Z0' ,
                    'R [ohms]'  : str(round(bus_thev[2].real, 5)) ,
                    'X [ohms] ' : str(round(bus_thev[2].imag, 5))                      
                }
        res_writer.writerow(z0_dict)
             
    outages =  ckt_outage  
    
    return sub_bus, pcc_bus, eor_bus, outages, bus_thev

def equip_withstand(fp, cesir_num, sub_bus, pcc_bus, outages):
    start_time = time.time()
    print('='*50)
    print('Running Equipment Ratings Withstand Screen... ')
    print('='*50)

    ##############################################################################
    # Get breaker ratings
    res_fstr = fp + '//CESIR_' + str(cesir_num) + '//Sub_Breakers' +'.csv'
    with open(res_fstr, 'w', newline='') as csvfile:
        header = ['Breaker Name', 'Model', 'Max Interrupting (A)', 'Max Interrupting Time (cyc)']
        res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
        # Write substation fault currents
        res_writer.writeheader()
        
        # Read breaker data
        cb_data = sub_bus.BREAKER
        for cb in cb_data: 
            # Check if rating is provided in MVA instead of kA
            intrp_rating = float(cb.INTRATING)
            if intrp_rating < 1200:
                intrp_rating =  intrp_rating/(np.sqrt(3) * sub_bus.KV) * 1e3
            flt_dict= {   'Breaker Name'     : cb.NAME ,
                          'Model'  : cb.MEMO ,
                          'Max Interrupting (A)'  : round(intrp_rating, 2) ,
                          'Max Interrupting Time (cyc)'  : round(cb.INTRTIME, 2) 
                          }
            res_writer.writerow(flt_dict)

    ############################################################################## 
    # init bus fault currents array
    sub_faults =[[0 ,0],
                 [0 ,0],
                 [0 ,0]] 
    sub_faults = np.array(sub_faults, dtype=float)
    

    
    # Update the new outage list from CESIR outage list (outages)
    # Removing LINE objects from the list
    new_out_obj = OlxObj.OUTAGE(option='ALL')  
    new_out_list = []
    for idx, out in enumerate(outages.outageLst):
        if '[LINE]' not in out.toString():
            new_out_list.append(out)
    new_out_obj.add_outageLst(new_out_list) 
    
    # Loop thru the three cases
    # I. Base case: Existing and proposed DG out of service
    # II. Existing cae: Only existing DG in-service
    # III. Future Case: All DG in-service
    for k in range(3):
        
        #Handle each case by taking GSU on/off:
        if k == 0: 
            print('Case I Outage List:')
            #outage the DER shunt elements if any
            out_shunt(2, cesir_num)
            for out in new_out_list:
               print('\t',out.toString())
               
        elif k ==1:
            print('Case II Outage List:')
            remove_lst = []
            for idx, out in enumerate(new_out_list):
               # Outage the DER shunt elements, if any
               out_shunt(2, cesir_num)
               
               # Remove GSU's connected to Exiting generation (Existing Generation in-service)
               if 'Exist' in out.toString() :
                   remove_lst.append(out)                  #  Append element to be removed
                   
                   
            # Remove existing GSUs from the outage list
            new_out_list = list(filter(lambda x: x not in remove_lst, new_out_list))
            
            # Check existing case  outage list
            print('Checking for the existing outage list')
            for out in outages.outageLst:
                print('\t',out.toString())
                
            # Check new  outage list
            print('Checking for new outage list')
            for out in new_out_list:
                print('\t',out.toString()) 
            
            #Update outage list
            new_out_obj.outageLst = new_out_list
            
        elif k==2:
            print('Case III Outage List:')    
            print('None') 
            new_out_obj.reset_outageLst()       
            #Set the DER shunt back in-service
            out_shunt(1, cesir_num)

        # Three phase sub bus fault simulation 
        ft_tph = OlxObj.SPEC_FLT.Classical(obj=sub_bus,fltApp='BUS',fltConn= '3LG',Z=[0.0,0.0], outage=new_out_obj)   
        OlxObj.OLCase.simulateFault(ft_tph,clearPrev=1)  
        i_abc= OlxObj.FltSimResult[-1].current()
        sub_faults[k,0] = abs(i_abc[0])
        
        # Single line to phase sub bus fault simulation
        ft_slg = OlxObj.SPEC_FLT.Classical(obj=sub_bus,fltApp='BUS',fltConn= '1LG:A',Z=[0.0,0.0], outage=new_out_obj) 
        OlxObj.OLCase.simulateFault(ft_slg,clearPrev=1)       
        i_seq= OlxObj.FltSimResult[-1].currentSeq()
        sub_faults[k,1] = 3*abs(i_seq[0])   #3I0
    
    # Update log
    msg = 'run the equipment withstand screen'
    update_log(time.time() - start_time, msg, fp)    
          
    # Write results to csv
    res_fstr = fp + '//CESIR_' + str(cesir_num) + '//Sub_Faults' +'.csv'
    with open(res_fstr, 'w', newline='') as csvfile:
        header = ['System Config.', 'Iph [Amps]', '3I0 [Amps]']
        res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
        # Write substation fault currents
        res_writer.writeheader()
        for k in range(3):
            flt_dict= {   'System Config.'     : k ,
                         'Iph [Amps]'  : round(sub_faults[k][0], 2) ,
                        '3I0 [Amps]' : round(sub_faults[k][1], 2)                       
                    }
            res_writer.writerow(flt_dict)
        
    return sub_faults, cb_data

def gnd_detection(fp, cesir_num, sub_bus, pcc_bus, eor_bus): 
    start_time = time.time()
    ##############################################################################
    # Ground fault detection screen
    print('='*50)
    print('Running Ground fault detection Screen... ')
    print('='*50)
    
    #init fault results for eor faults
    sub_eor = []    
    remove_lst = []
    
    # Check if it is a delta circuit (4.8 kV)
    if round(sub_bus.kV,1) == 4.8:
        print('Delta 4.8 ckt. This screen does not apply')
        # Convert sub_eor fault list to an array
        sub_eor = np.array(sub_eor) 
    
    else:    
        # Select a line to monitor current
        try:
            monitor_line = OlxObj.OLCase.findLINE(sub_bus, pcc_bus, "1")
            print('\t',monitor_line.toString())
        except:
            print('Make sure the study line has the ckt ID set to 1')        
        
        # Apply SLG fault at the EOR bus with future DG off/on
        for dg_on in range(2):
            
            # Define the fault outage
            outages = OlxObj.OUTAGE(option='ALL')
            # Identify Existing XFMRs at the PCC bus to remove from the outage list
            outages.build_outageLst(obj=pcc_bus,tiers=1,wantedTypes=['XFMR'])       # Only one tier wanted        
            for idx, out in enumerate(outages.outageLst):
               # Remove GSU's connected to Exiting generation (Existing Generation in-service) 
               # and remove elements that are not connected to the PCC bus
               if 'Exist' in out.toString() or 'PCC' not in out.toString() :
                   remove_lst.append(out)                  # Append element to be removed
                   
            #Outage/restore cesir shunt elements, if any
            if dg_on == 0:
                out_shunt(2, cesir_num) 
            else:
                #Restore shunt elements        
                out_shunt(1, cesir_num)                                          
                   
            # Remove existing GSUs from the outage list
            outages.outageLst = list(filter(lambda x: x not in remove_lst, outages.outageLst))    
            
            
            # Check updated outage list
            print('Ground Sensitivity Outage list:')
            for out in outages.outageLst:
                print('\t',out.toString())   
       
                
            if dg_on == 0:
                print('running EOR SLG fault with DG OOS')
                ft_eor = OlxObj.SPEC_FLT.Classical(obj=eor_bus,fltApp='BUS',fltConn= '1LG:A',Z=[0.0,0.0], outage=outages) 
                OlxObj.OLCase.simulateFault(ft_eor,1)                  # clear previous result = 1
                i_seq= OlxObj.FltSimResult[-1].currentSeq(monitor_line)
                i_gnd = 3*abs(i_seq[0])
                #Initiate settings values
                rly_name = ''
                pri_pu = ''
                op_time= ''                
                #get the gnd relay/elem operating time
                for rly_gp in sub_bus.RLYGROUP:
                    # Check if the relay group is attached to the line of study
                    if rly_gp.equipment.guid == monitor_line.guid:
                        for gnd_oc in rly_gp.RLYOCG:
                            rly_name = gnd_oc.toString()
                            #Check if relay is in service
                            if gnd_oc.flag == 1:
                                #append the relay operating time to its respective sublist
                                op_time = OlxObj.FltSimResult[-1].optime(gnd_oc,1,1)
                                op_time = op_time[0]
                                # pickup = gnd_oc.getSetting('CT')*gnd_oc.getSetting('PICKUPTAP')     #gnd oc pickup in primary amps (OlxAPI V2)
                                pri_pu = gnd_oc.CT*gnd_oc.PICKUPTAP   #gnd oc pickup in primary amps
                # Append results to the sub_eor list
                sub_eor.append([rly_name, pri_pu, i_gnd, 'DG OFF', op_time])
                
     
                
            else:
                print('running EOR SLG fault with DG in-service')
                outages.reset_outageLst()                   
                ft_eor = OlxObj.SPEC_FLT.Classical(obj=eor_bus,fltApp='BUS',fltConn= '1LG:A',Z=[0.0,0.0], outage=outages) 
                OlxObj.OLCase.simulateFault(ft_eor,clearPrev=1)                       # clear previous result = 1
                i_seq= OlxObj.FltSimResult[-1].currentSeq(monitor_line)
                i_gnd = 3*abs(i_seq[0])
                #Initiate settings values
                rly_name = ''
                pri_pu = ''
                op_time= '' 
                #get the gnd relay/elem operating time
                for rly_gp in sub_bus.RLYGROUP:
                    # Check if the relay group is attached to the line of study
                    if rly_gp.equipment.guid == monitor_line.guid:
                        for gnd_oc in rly_gp.RLYOCG:
                            rly_name = gnd_oc.toString()
                            #Check if relay is in service
                            if gnd_oc.flag == 1:
                                #append the relay operating time to its respective sublist
                                op_time = OlxObj.FltSimResult[-1].optime(gnd_oc,1,1)
                                op_time = op_time[0]
                                # pickup = gnd_oc.getSetting('CT')*gnd_oc.getSetting('PICKUPTAP')     #gnd oc pickup in primary amps (OlxAPI V2)
                                pri_pu = gnd_oc.CT*gnd_oc.PICKUPTAP    #gnd oc pickup in primary amps
                # Append results to the sub_eor list
                sub_eor.append([rly_name, pri_pu, i_gnd, 'DG ON', op_time])
                
        
        # Update the log
        msg = 'run the ground sensitivity screen'
        update_log(time.time() - start_time, msg, fp)
        
        # Convert sub_eor fault list to an array
        sub_eor = np.array(sub_eor)       
                
        # Write results to csv
        res_fstr = fp + '//CESIR_' + str(cesir_num) + '//Gnd_Sensitivity' +'.csv'
        with open(res_fstr, 'w', newline='') as csvfile:
            # header = ['DG on/off', 'Sub 3I0 [Amps]']
            header = ['Relay', 'Pickup [Pri. Amps]', '3I0', 'DG On/Off', 'Op Time [cyc]']
            res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
            # Write substation fault currents
            res_writer.writeheader()
            if len(sub_eor) > 0 :
                n_rows, _ = sub_eor.shape
                for k in range(n_rows):
                    flt_dict= {   'Relay'                       : sub_eor[k,0] ,
                                  'Pickup [Pri. Amps]'          : sub_eor[k,1] ,
                                  '3I0'                         : sub_eor[k,2] ,
                                  'DG On/Off'                   : sub_eor[k,3],
                                  'Op Time [cyc]'               : sub_eor[k,4]
                            }
                    res_writer.writerow(flt_dict)

    return sub_eor

def run_dgfov(fp, cesir_num,sub_bus, pcc_bus, eor_bus):
    start_time = time.time()
    ##############################################################################
    # Distribution overvoltage screen
    print('='*50)
    print('Running Distribution overvoltage screen... ')
    print('='*50)
    
    res_dgfov = []
    
    # Check if it is a delta circuit (4.8 kV)
    if round(sub_bus.kV,1) == 4.8:
        print('Delta 4.8 ckt. DGFOV screen does not apply')
    
    else:
    
        outstr_lst = []
        faulted_buses = [sub_bus, pcc_bus, eor_bus]
        
        # Check if it is a tap bus
        # Tap circuits are surrounded by lines at the same kv level. 
        # There should be no distribution transformer other than possibly a GSU built for the aggregated generation
        
        
        # Isolate the source sub bus by outaging all branches, except the ckt in study
        outages = OlxObj.OUTAGE(option='ALL')
        #Build outage list
        outages.outageLst = sub_bus.LINE + sub_bus.XFMR + sub_bus.XFMR3  + sub_bus.SWITCH
        # outages.build_outageLst(obj=sub_bus,tiers=1,wantedTypes=['LINE','XFMR','XFMR3','SHIFTER','SWITCH'])       # Only one tier wanted
        for idx, out in enumerate(outages.outageLst):
            outstr_lst.append(out.toString())        #Append element string name
            if 'PCC' in out.toString():
               outstr_lst.remove(out.toString())        #Append element string name
               outages.outageLst.remove(out)
               print(' DGFOV SCREEN - Removing PCC line branch from the outage list: ' + out.toString())
            
            # # Make sure that only elements connected to the sub bus are included in the outage list
            # # Remove everything that might have been added beyond it, with tier 1
            # elif sub_bus.name not in out.toString():
            #     outstr_lst.remove(out.toString())        #Append element string name
            #     outages.outageLst.remove(out)     
            #     print(' DGFOV SCREEN - Removing terminals connected beyond the sub/tap bus from the outage list: ' + out.toString())

        
        # Add the gsu xfmr from the existing circuit generation to the outage list if not included yet
        # Add element str name to a list in order to check for duplicates
        pcc_outages = OlxObj.OUTAGE(option='ALL')
        pcc_outages.outageLst = pcc_bus.XFMR 
        for out in pcc_outages.outageLst:
            # Add existingG GSU connected to PCC bus
            # Do not include existing GSU that are not connected to the pcc bus
            # Check for duplicates from the outstr_lst
           if 'Exist' in out.toString() and out.toString() not in outstr_lst:
               outages.outageLst.append(out) 
        del pcc_outages
        
        for out in outages.outageLst:
            print(out.toString())
        
        #Loop the ground faults from the Substation towards the EOR
        for f_bus in faulted_buses:
            fs = OlxObj.SPEC_FLT.Classical(obj=f_bus,fltApp='BUS',fltConn='1LG:A',Z=[0,0], outage=outages)
            OlxObj.OLCase.simulateFault(specFlt=fs,clearPrev=0)
            res = OlxObj.FltSimResult[-1]
            v_arr = res.voltage(f_bus)
            vb_mag = abs(v_arr[1])
            vc_mag = abs(v_arr[2])
            # r0_x1 = res.XR_ratio[2]     
            # x0_x1 = res.XR_ratio[3]  
            # XR_Ratio is not resulting in same pos/zero seq ratios
            Thev_arr = res.Thevenin
            r0_x1 = Thev_arr[2].real/Thev_arr[0].imag
            x0_x1 = Thev_arr[2].imag/Thev_arr[0].imag        
                    
            res_dgfov.append(np.array([round(vb_mag,4), round(vc_mag,4), round(r0_x1, 4), round(x0_x1,4)]))
            
        # Update log
        msg = 'run the DGFOV screen'
        update_log(time.time() - start_time, msg, fp)
            
        # Write results to csv
        res_fstr = fp + '//CESIR_' + str(cesir_num) + '//DGFOV_Results' +'.csv'
        with open(res_fstr, 'w', newline='') as csvfile:
            header = ['Gnd Fault Location', 'Vb [kV]', 'Vc [kV]', 'R0/X1', 'X0/X1']
            res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
            # Write substation fault currents
            res_writer.writeheader()
            for k in range(3):
                flt_dict= {   'Gnd Fault Location'     : faulted_buses[k].toString() ,
                             'Vb [kV]'  : round(res_dgfov[k][0], 4) ,
                             'Vc [kV]'  : round(res_dgfov[k][1], 4)  ,  
                             'R0/X1'  : round(res_dgfov[k][2], 4)  ,
                             'X0/X1'  : round(res_dgfov[k][3], 4)  
                        }
                res_writer.writerow(flt_dict)

    return res_dgfov

def run_tgfov(fp, cesir_num, sub_bus, bus_kv):
    '''
    This function traces the transmission line and identifies the upstream remote substations. 
    Similar to the D-GFOV, this function outage all sources to island the area of study
    This function runs faults at the distribution substation high side bus 
    and on each transmission remote end bus.
    '''
    
    start_time = time.time()
    # Outputs
    screen_result = 'N/A'
    result_lst = []
    sub_xfmr_conn= []
    
    #Get the substation high-side bus   
    sub_tbus  = None                                                   
    sub_xfmrs = sub_bus.XFMR + sub_bus.XFMR3
    for xfmr in sub_xfmrs:
        # Step up at the transmission xfmr:
        if xfmr.flag == 1 and (sub_bus.NAME.upper() in xfmr.BUS2.NAME.upper() ) and xfmr.BUS2.KV > sub_bus.KV:
            sub_tbus = xfmr.BUS2
            # Get the high side xfmr winding connection
            if xfmr.CONFIGS == 'G' :
                sub_xfmr_conn.append('Wye-Solidly Grounded')
                
            elif xfmr.CONFIGS == 'E' :
                sub_xfmr_conn.append('Delta')
                
            else:
                sub_xfmr_conn.append('Input Manually')
                
            # Get the low side xfmr winding connection
            if xfmr.CONFIGP == 'G' :
                sub_xfmr_conn.append('Wye-Solidly Grounded')
                
            elif xfmr.CONFIGP == 'E' :
                sub_xfmr_conn.append('Delta')
                
            else:
                sub_xfmr_conn.append('Input Manually')
                
            # Transmission bus identified. Skip the for loop
            break
            
        elif xfmr.flag == 1 and  (sub_bus.NAME.upper() in xfmr.BUS1.NAME.upper()) and xfmr.BUS1.KV > sub_bus.KV:
            sub_tbus = xfmr.BUS1 
            # Get the high side xfmr winding connection
            if xfmr.CONFIGP == 'G' :
                sub_xfmr_conn.append('Wye-Solidly Grounded')
                
            elif xfmr.CONFIGP == 'D' :
                sub_xfmr_conn.append('Delta')
                
            else:
                sub_xfmr_conn.append('Input Manually')
                
            # Get the low side xfmr winding connection
            if xfmr.CONFIGS == 'G' :
                sub_xfmr_conn.append('Wye-Solidly Grounded')
                
            elif xfmr.CONFIGS == 'D' :
                sub_xfmr_conn.append('Delta')
                
            else:
                sub_xfmr_conn.append('Input Manually')
            
            # Transmission bus identified. Skip the for loop
            break
    
    # Check for tap circuits where the tap bus divides T&D circuits        
    if sub_tbus is None and sub_bus.TAP and sub_bus.KV == 34.5:
        sub_tbus = sub_bus              # transmission bus same as the tap bus
        
    
    if sub_tbus is None:
        msg = 'attempt to find the high side transmission bus. Make sure to check if high side bus matches the low side bus name'
        update_log(time.time()- start_time, msg, fp)
        return result_lst, sub_xfmr_conn
    
    # Get the remote substation bus list
    try:
        # rem_ends, tline_lst = get_upstreamSubs(sub_tbus)
        rem_ends, tline_lst = getRemoteEnds(sub_tbus.HANDLE)
        # Convert the obj line list to a line name list
        tline_lst = [ln.NAME for ln in tline_lst]
    except:
        # Skip screen if failed to trace upstram subs
        return result_lst, sub_xfmr_conn
    
    # Create an island by isolating all sources from the remote ends# Removing LINE objects from the list
    island_outages = OlxObj.OUTAGE(option='ALL')  
    for rem in rem_ends:
        #Add all line sources to the outage list but the transmission line in area of study  
        if len(rem.LINE) >1 and len(rem.RLYGROUP)>1:        # If there is only one line connected to the remote bus, it should not be outaged. Same apply for not real buses
            for ln in rem.LINE:
                # Exclude the transmission line(s) of study
                if ln.NAME.strip() not in tline_lst:
                    island_outages.add_outageLst(ln)
                
        #Add all other sources to the outage list 
        island_outages.outageLst =  island_outages.outageLst + rem.XFMR + rem.XFMR3 + rem.SWITCH
        
        # Display all elements within the island outage lst:
        for out in island_outages.outageLst:
            print(out.toString())
        
    # Apply SLG faults ot the transmission buses within the island
    # Fault 1: distribution substation bus
    fault = OlxObj.SPEC_FLT.Classical(obj=sub_tbus,fltApp='BUS',fltConn= '1LG:A',Z=[0.0,0.0], outage=island_outages) 
    OlxObj.OLCase.simulateFault(fault,1)  
    res = OlxObj.FltSimResult[-1]     
    v_arr = res.voltage(sub_tbus)
    vb_mag = abs(v_arr[1])
    vc_mag = abs(v_arr[2])
    
    result_lst.append([sub_tbus.NAME, sub_tbus.KV, vb_mag, vc_mag])
    
    # Faults 2&3: remote end bus faults
    for rem in rem_ends:
        fault = OlxObj.SPEC_FLT.Classical(obj=rem,fltApp='BUS',fltConn= '1LG:A',Z=[0.0,0.0], outage=island_outages) 
        OlxObj.OLCase.simulateFault(fault,1)  
        res = OlxObj.FltSimResult[-1]
        v_arr = res.voltage(rem)
        vb_mag = abs(v_arr[1])
        vc_mag = abs(v_arr[2])        
        result_lst.append([rem.NAME, rem.KV, vb_mag, vc_mag])
    
    # Update log
    msg = 'run the TGFOV screen'
    update_log(time.time()- start_time, msg, fp)
    
    # Write results to csv
    res_fstr = fp + '//CESIR_' + str(cesir_num) + '//TGFOV_Results' +'.csv'
    with open(res_fstr, 'w', newline='') as csvfile:
        header = ['Gnd Fault Location', 'Nominal Voltage [kV]' , 'Vb [kV]', 'Vc [kV]']
        res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
        # Write substation fault currents
        res_writer.writeheader()
        for bus_flt in result_lst:
            flt_dict= {   'Gnd Fault Location'     : bus_flt[0] ,
                          'Nominal Voltage [kV]'   : bus_flt[1] ,
                         'Vb [kV]'  : round(bus_flt[2], 4) ,
                         'Vc [kV]'  : round(bus_flt[3], 4)  
                    }
            res_writer.writerow(flt_dict)
            

    
    return  result_lst, sub_xfmr_conn

def run_backfeed(fp, cesir_num, sub_bus, pcc_bus):
    '''
    This function applies a THP and a SLG fault on the distribution source bus
    and compare the fault current contribution from the circuit DG
    No outages are applied for this screen.
    The relay pcikup and op times are calculated from the modeled settings
    '''
    result_lst= []
    start_time = time.time()
    # Select a line to monitor current
    monitor_line = OlxObj.OLCase.findLINE(sub_bus, pcc_bus, "1")
    
    #Fault tpye list
    fault_lst = [ '3LG', '1LG:A']
    for fault_type in fault_lst:
        # Distribution substation fault
        fault = OlxObj.SPEC_FLT.Classical(obj=sub_bus,fltApp='BUS',fltConn= fault_type,Z=[0.0,0.0], outage=None) 
        OlxObj.OLCase.simulateFault(fault,0)
    
        # Read fault results
        res = OlxObj.FltSimResult[-1] 
        i_seq= res.currentSeq(monitor_line)
        
        # Get the gnd relay/elem operating time
        for rly_gp in sub_bus.RLYGROUP:
            # Check if the relay group is attached to the line of study, only for 3PH faults
            if fault_type == '3LG' and rly_gp.equipment.guid == monitor_line.guid:
                i_ph = abs(i_seq[1])
                rly_name = ''
                op_time = ''
                pri_pu = ''
                for ph_oc in rly_gp.RLYOCP:
                    #Check if relay is active in the model
                    rly_name = ph_oc.toString()
                    if ph_oc.flag == 1:
                        #append the relay operating time to its respective sublist
                        op_time = OlxObj.FltSimResult[-1].optime(ph_oc,1,1)
                        op_time = op_time[0]
                        # pri_pu = ph_oc.getSetting('CT')*ph_oc.getSetting('PICKUPTAP')     #ph oc pickup in primary amps (OlxAPI V2)                        
                        pri_pu = ph_oc.CT*ph_oc.PICKUPTAP   #gnd oc pickup in primary amps                        
                    
                    else:
                        print('Phase relay is marked out of service')
                        op_time = 'Relay OOS'
                        pri_pu =  9999
                        
                # Append the results to the rescpective list        
                result_lst.append([fault_type, rly_name, pri_pu, i_ph, op_time])   #Read the pos seq current (I1)
            
            # Check if the relay group is attached to the line of study, only for SLG faults, excluding delta ckts
            elif (fault_type == '1LG:A' and rly_gp.equipment.guid == monitor_line.guid and round(sub_bus.kV,1) != 4.8):
                i_gnd = 3*abs(i_seq[0])
                rly_name = ''
                op_time = ''
                pri_pu = ''
                for gnd_oc in rly_gp.RLYOCG:
                    #Check if relay is active in the model
                    if gnd_oc.flag == 1:
                        #append the relay operating time to its respective sublist
                        op_time = OlxObj.FltSimResult[-1].optime(gnd_oc,1,1)
                        op_time = op_time[0]
                        # pri_pu = gnd_oc.getSetting('CT')*gnd_oc.getSetting('PICKUPTAP')     #gnd oc pickup in primary amps (OlxAPI V2)
                        pri_pu = gnd_oc.CT*gnd_oc.PICKUPTAP   #gnd oc pickup in primary amps                        
                    
                    else:
                        print('Ground relay is marked out of service')
                        op_time = 'Relay OOS'
                        pri_pu =  9999
                        
                 # Append the results to the rescpective list 
                result_lst.append([fault_type, rly_name, pri_pu, i_gnd, op_time])   #Read the zero seq current (3I0)
            
            elif (fault_type == '1LG:A' and rly_gp.equipment.guid == monitor_line.guid ) :
                print('Ground fault screen backfeed is not applicable (delta ckt)')
                result_lst.append(['1LG:A', 'N/A', 9999, 0, 'N/A'])   
                
    # Update log
    msg = 'run the generation backfeed screen'
    update_log(time.time()- start_time, msg, fp)
                
    # Convert result_lst to an array
    result_arr = np.array(result_lst)
    # Write results to csv
    res_fstr = fp + '//CESIR_' + str(cesir_num) + '//Gen_Backfeed' +'.csv'
    with open(res_fstr, 'w', newline='') as csvfile:
        # header = ['DG on/off', 'Sub 3I0 [Amps]']
        header = ['Faulted Sub', 'Fault Type','Relay', 'Pickup', 'Op Current', 'Op Time [cyc]']
        res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
        # Write substation fault currents
        res_writer.writeheader()
        if result_arr.size != 0:
            n_rows, _ = result_arr.shape
            for k in range(n_rows): 
                flt_dict= {   'Faulted Sub'         : sub_bus.NAME    ,
                              'Fault Type'          : result_arr[k,0] ,
                              'Relay'               : result_arr[k,1] ,
                              'Pickup'              : result_arr[k,2] ,
                              'Op Current'          : round(float(result_arr[k,3]), 2),
                              'Op Time [cyc]'       : result_arr[k,4]
                        }
                res_writer.writerow(flt_dict)
    
    return result_arr
  
def run_infeed(fp, cesir_num, sub_bus, outages):
    '''
    This function simulates faults on all remote ends of the transmisison line and checks
    the distance protection coverage for system normal and with a single contingency

    '''
    start_time = time.time()
    # Outputs
    dist_settings = []
    dist_result = np.array([])
    monitored_lines = []
    
    #Get the substation high-side bus   
    sub_tbus  = None                                                   
    sub_xfmrs = sub_bus.XFMR + sub_bus.XFMR3
    for xfmr in sub_xfmrs:
        # Step up at the transmission xfmr:
        if (sub_bus.NAME.upper() in xfmr.BUS2.NAME.upper() ) and xfmr.BUS2.KV > sub_bus.KV:
            sub_tbus = xfmr.BUS2 
        elif (sub_bus.NAME.upper() in xfmr.BUS1.NAME.upper() ) and xfmr.BUS1.KV > sub_bus.KV:
            sub_tbus = xfmr.BUS1 
    
    # Check for tap circuits where the tap bus divides T&D circuits        
    if sub_tbus is None and sub_bus.TAP and sub_bus.KV == 34.5:
        sub_tbus = sub_bus              # transmission bus same as the tap bus        
    
    if not sub_tbus:
        print('Could not find the high side transmission bus')
        return dist_settings, dist_result
    
    # Get the remote substation bus list
    try:
        # rem_ends, tline_lst = get_upstreamSubs(sub_tbus)
        rem_ends, tline_lst = getRemoteEnds(sub_tbus.HANDLE)
        # Convert the obj line list to an line name list
        tline_lst = [ln.NAME for ln in tline_lst]
        
    except:
        # Skip screen if failed to trace upstram subs
        return dist_settings, dist_result
    
    # Check if the remote ends are equipped with distance protection
    # Substation | Type | Settings Name | Relay Model | ZTR | Z2 Reach | MTA 

    k0mag = 0
    k0ang = 0
    for rem in rem_ends:
        for rly_gp in rem.RLYGROUP:
            #Select the relay group from the line of study
            ln = OlxObj.OLCase.findLINE(rly_gp.terminal.BUS1, rly_gp.terminal.BUS2, rly_gp.terminal.CID)
            if (ln is not None) and (ln.NAME in tline_lst):
                monitored_lines.append([ln.BUS1 , ln.BUS2, ln.CID])                                # Append the line object for monitoring volt and curr
                # Phase distance settings
                for ph_dst in rly_gp.RLYDSP:
                    #Check if relay is active in the model
                    if ph_dst.flag == 1:
                        #append the relay settings info to the settings list (Distance relay type 1)
                        try:
                            model = ph_dst.TYPE
                            ztr = ph_dst.getSetting('VT') / ph_dst.getSetting('CT') 
                            z2_reach = ph_dst.getSetting('REACH')[1] * ztr          # Zone Phase 2 Pri. Ohms
                            z2_ang = ph_dst.getSetting('Z2_Ang.')
                            dist_settings.append([rem.NAME, 'Phase', ph_dst.ID, model, ztr, z2_reach, z2_ang, 'N/A', 'N/A']) 
                        except:
                            #append the relay settings info to the settings list (Distance relay type 2)
                            try:
                                model = ph_dst.TYPE
                                ptr = ph_dst.getSetting('PT Ratio')                        
                                ptr = int(ptr.split(':')[0]) if isinstance(ptr, str) else ptr
                                ctr = ph_dst.getSetting('CT ratio')
                                ctr = int(ctr.split(':')[0]) if isinstance(ctr, str) else ctr                                    
                                ztr = ptr/ ctr
                                z2_reach = float(ph_dst.getSetting('Z2_Imp.')) * ztr          # Zone Phase 2 Pri. Ohms
                                z2_ang = float(ph_dst.getSetting('Z2_Ang.'))
                                dist_settings.append([rem.NAME, 'Phase', ph_dst.ID, model, ztr, z2_reach, z2_ang, 'N/A', 'N/A']) 
                                
                            except:   
                                #append the relay settings info to the settings list (Distance relay type 2)
                                try:
                                    model = ph_dst.TYPE
                                    ptr = ph_dst.getSetting('PT Ratio')                        
                                    ptr = int(ptr.split(':')[0]) if isinstance(ptr, str) else ptr
                                    ctr = ph_dst.getSetting('CT ratio')
                                    ctr = int(ctr.split(':')[0]) if isinstance(ctr, str) else ctr                                    
                                    ztr = ptr/ ctr
                                    z2_reach = float(ph_dst.getSetting('Z2_X')) * ztr          # Zone Phase 2 Pri. Ohms
                                    z2_ang = float(ph_dst.getSetting('Z3_Ang.'))
                                    dist_settings.append([rem.NAME, 'Phase', ph_dst.ID, model, ztr, z2_reach, z2_ang, 'N/A', 'N/A']) 
                                except:
                                    try:
                                        model = ph_dst.TYPE
                                        ptr = ph_dst.getSetting('PT Ratio')                        
                                        ptr = int(ptr.split(':')[0]) if isinstance(ptr, str) else ptr
                                        ctr = ph_dst.getSetting('CT ratio')
                                        ctr = int(ctr.split(':')[0]) if isinstance(ctr, str) else ctr                                    
                                        ztr = ptr/ ctr
                                        z2_reach = float(ph_dst.getSetting('Z2P')) * ztr          # Zone Phase 2 Pri. Ohms
                                        z2_ang = float(ph_dst.getSetting('Z1ANG'))
                                        dist_settings.append([rem.NAME, 'Phase', ph_dst.ID, model, ztr, z2_reach, z2_ang, 'N/A', 'N/A']) 
                                    except:    
                                        dist_settings.append([rem.NAME, 'Phase', ph_dst.ID, model, '', '', '', 'N/A', 'N/A']) 
                        
                # Ground distance settings
                for gnd_dst in rly_gp.RLYDSG:
                    #Check if relay is active in the model
                    if gnd_dst.flag == 1:
                        #append the relay settings info to the settings list
                        try:
                            model = gnd_dst.TYPE
                            ztr = gnd_dst.getSetting('VT') / ph_dst.getSetting('CT') 
                            z2_reach = gnd_dst.getSetting('REACH')[1] * ztr          # Zone Ground 2 Pri. Ohms
                            z2_ang = gnd_dst.getSetting('Z2_Ang.')
                            # Get k0 comp. factor for Zone 2 Dist. Gnd elements
                            k0mag = gnd_dst.getSetting('K2 Mag')
                            k0ang = gnd_dst.getSetting('K2 Ang')
                            
                            model = gnd_dst.TYPE
                            ptr = gnd_dst.getSetting('PT Ratio')                        
                            ptr = int(ptr.split(':')[0]) if isinstance(ptr, str) else ptr
                            ctr = gnd_dst.getSetting('CT ratio')
                            ctr = int(ctr.split(':')[0]) if isinstance(ctr, str) else ctr                                    
                            ztr = ptr/ ctr
                            z2_reach = float(gnd_dst.getSetting('Z2_Imp.')) * ztr          # Zone Ground 2 Pri. Ohms
                            z2_ang = float(gnd_dst.getSetting('Z2_Ang.'))
                            k0mag = float(gnd_dst.getSetting('K2 Mag') ) 
                            k0ang = float(gnd_dst.getSetting('K2 Ang') ) 
                            dist_settings.append([rem.NAME, 'Ground', gnd_dst.ID, model, ztr, z2_reach, z2_ang, k0mag, k0ang]) 
                        except:
                            dist_settings.append([rem.NAME, 'Ground', gnd_dst.ID, model, '', '', '', k0mag, k0ang])  
            
    
    if not dist_settings:
        #Update log
        msg = 'run the transmission infeed screen. The transmission line is not equipped with distance protection'
        update_log(time.time() - start_time, msg, fp)     
        return dist_settings, dist_result
    
    else:
        # If distance protection exists, simulate faults on the opposite terminals where distance protection is present
        dist_result = get_zapp(rem_ends, monitored_lines, outages, k0mag, k0ang, cesir_num)
        
        # Convert result_lst to an array
        dist_result = np.array(dist_result)
        
        # Write results to csv
        res_fstr = fp + '//CESIR_' + str(cesir_num) + '//Transmission_Infeed' +'.csv'
        with open(res_fstr, 'w', newline='') as csvfile:
            # header = ['DG on/off', 'Sub 3I0 [Amps]']
            header = ['Terminal', 'Fault Type','Faulted Bus', 'Local Bus', 'Zapp [ohm]', 'Zang [deg]', 'N-1 Contingency']
            res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
            # Write substation fault currents
            res_writer.writeheader()            
            if len(dist_result) > 0 :
                n_rows, _ = dist_result.shape
                for k in range(n_rows): 
                    flt_dict= {   'Terminal'            : dist_result[k,0] ,
                                  'Fault Type'          : dist_result[k,1] ,
                                  'Faulted Bus'         : dist_result[k,2] ,
                                  'Local Bus'           : dist_result[k,3] ,
                                  'Zapp [ohm]'          : dist_result[k,4] ,
                                  'Zang [deg]'          : dist_result[k,5] ,
                                  'N-1 Contingency'     : dist_result[k,6] 
                            }
                    res_writer.writerow(flt_dict)   
        
        #Update log
        msg = 'run the transmission infeed screen'
        update_log(time.time() - start_time, msg, fp)                    
        
        # Convert result_lst to an array
        dist_settings = np.array(dist_settings)
        # Write distance settings to csv
        res_fstr = fp + '//CESIR_' + str(cesir_num) + '//Distance_Settings' + '.csv'
        with open(res_fstr, 'w', newline='') as csvfile:
            header = ['Terminal', 'Protection Type','Relay ID', 'Relay Model', 'ZTR' ,'Zone 2 [ohm]', 'MTA [deg]', 'K0 Mag' , 'K0 Ang' ]
            res_writer = csv.DictWriter(csvfile, delimiter=',', fieldnames = header )
            # Write substation fault currents
            res_writer.writeheader()            
            if len(dist_settings) > 0 :
                n_rows, _ = dist_settings.shape
                for k in range(n_rows): 
                    flt_dict= {   'Terminal'            : dist_settings[k,0] ,
                                  'Protection Type'     : dist_settings[k,1] ,
                                  'Relay ID'            : dist_settings[k,2] ,
                                  'Relay Model'         : dist_settings[k,3] ,
                                  'ZTR'                 : dist_settings[k,4] ,
                                  'Zone 2 [ohm]'        : dist_settings[k,5] ,
                                  'MTA [deg]'           : dist_settings[k,6] ,
                                  'K0 Mag'              : dist_settings[k,7] ,
                                  'K0 Ang'              : dist_settings[k,8] 
                            }
                    res_writer.writerow(flt_dict)  
        
     
            
    return dist_settings, dist_result
  
def out_shunt(flag, cesir_num):
    '''
    This function loops thru all shunt elements contained in the arguement list
    Setting their respective flag and posting the data update
    flag = 1 (in-service)
    flag = 2 (out-of-service)
    '''
    # sys_shunts = OlxObj.OLCase.SHUNT
    sht_tag = 'CESIR' + str(cesir_num)
    sys_shunt_handles = OlxAPI.FindEquipmentByTag(sht_tag, 4)                     # TC_SHUNT element obtject type integer: 4
    sh_lst = []
    for handle in sys_shunt_handles:
        sh = OlxObj.__getOBJ__(handle)
        sh_lst.append(sh)

    out = None
    try:
        if len(sh_lst) > 0:
            for sh in sh_lst:
                # print(sh.toString())
                # print('Existing flag: ', sh.FLAG)
                sh.FLAG = flag
                sh.postData()
                # print('Updated flag: ', sh.FLAG)
            #Successful update
            out = True
        
    
    except:
        print('Error updating shunt in-service flag')
    
    return out

def get_studycase(tbus):
    
    
    if tbus.TAP == 0:
        # This is not a tap bus
        caseofstudy = 3
    else:
        # Search for line relays on the T-lines at the substation
        # If none: Area of study=1
        rg_cnt = 0                                      # This var stores the cnt of lines with relay groups
        if tbus.RLYGROUP:
            for rg in tbus.RLYGROUP:
                if '[LINE]' in rg.EQUIPMENT.toString():
                    rg_cnt += 1
            # Get  the number of transmission lines connected to the substation    
            ln_cnt = len(tbus.LINE)
            if rg_cnt == 0:
                caseofstudy = 1
            elif rg_cnt == ln_cnt:
                caseofstudy = 3
            else:
                caseofstudy = 2
        else:
            # Bus without relay groups
            caseofstudy = 1
               
    return caseofstudy    
 

def getRemoteEnds(bhnd):
    """
    Function modifed from OlxAPI getRemoteTerminals and getRemoteTerminals_str
    This function finds all remote end of all branches (from a bus).
    It is capable of identifying the remote line terminals from radial and networked lines
             Buses not marked as tap bus are still handled by additional checks

        Args :
            bhnd :  bus handle

        returns :
            rem_buses: list of remote bus objects
            line_lst: list of the line objects between the remote buses

        Raises:
            OlrxAPIException
    """
    
    from OlxAPIConst import TC_BRANCH, TC_LINE,TC_SWITCH,TC_SCAP,TC_PS,TC_XFMR,TC_XFMR3
    br_res = getBusEquipmentData([bhnd],TC_BRANCH)[0]
    bus_res = []
    #
    typeConsi = [TC_LINE,TC_SWITCH,TC_SCAP,TC_PS,TC_XFMR,TC_XFMR3] # all type of branch
    for br1 in br_res:
        bra,bt,ba,equip = getRemoteTerminals(br1,typeConsi)
        bus_res.append(ba)
    
    rem_buses = []    
    for i in range(len(br_res)):
        # branch_str = fullBranchName(br_res[i]) 
        branch_str = OlxObj.OLCase.toOBJ(br_res[i]).toString()
        branch_bus1 = OlxObj.OLCase.toOBJ(br_res[i]).bus1.name
        branch_bus2 = OlxObj.OLCase.toOBJ(br_res[i]).bus2.name
        branch_cid = OlxObj.OLCase.toOBJ(br_res[i]).cid
        in_service = False
        if len(bus_res[i]) == 0:
            in_service = False
            rem_buses.append({
            "branch": branch_str,
            "bus": "\t0 remote terminal (branch out of service)\n"
            })
        else:
            in_service = True
            
    
        for j in range(len(bus_res[i])):
            bus_obj =  OlxObj.OLCase.toOBJ(bus_res[i][j]) 
            if len(bus_res[i]) > 1:
                rem_buses.append({
                "Branch": branch_str,
                "Branch Bus 1": branch_bus1,
                "Branch Bus 2": branch_bus2,
                "Branch CID": branch_cid,
                "Branch_status": in_service,
                "Bus Name": bus_obj.NAME,
                "Bus kV": bus_obj.KV,
                "Is Tap Bus": bus_obj.TAP
                })
            else:
                rem_buses.append({
                "Branch": branch_str,
                "Branch Bus 1": branch_bus1,
                "Branch Bus 2": branch_bus2,
                "Branch CID": branch_cid,
                "Branch_status": in_service,
                "Bus Name": bus_obj.NAME,
                "Bus kV": bus_obj.KV,
                "Is Tap Bus": bus_obj.TAP
                })
                
    rem_buses = pd.DataFrame(rem_buses)            
    
    # Delete all buses with different kV level
    bus_kv = OlxObj.OLCase.toOBJ(bhnd).KV
    rem_buses = rem_buses[rem_buses["Bus kV"] == bus_kv] 
    # Remove buses from the branch where the PCC is located (Not Applicable)
    rem_buses = rem_buses[rem_buses["Bus Name"] != "PCC/EOR"] 
    # Get the real T-substation buses (not a tap bus)
    real_buses = rem_buses[rem_buses["Is Tap Bus"] == 0] 
    # Get the tap buses
    tap_buses = rem_buses[rem_buses["Is Tap Bus"] == 1] 
    # Verify which real buses have line protection. Include all other buses to the tap bus df
    for idx, bus_row in real_buses.iterrows():        
        rem_bus = OlxObj.OLCase.findBUS(real_buses.loc[idx,'Bus Name'], real_buses.loc[idx,'Bus kV'] )
        # Loop through all lines connected to this bus and verify that a relay group exists
        for ln in rem_bus.LINE:
            rly_gps = ln.RLYGROUP
            if all( x is None for x in rly_gps) and ln.flag ==1:                # Ignore out of service lines that will not have relay or modeled to represent an NO
                # Update the tap column flag
                real_buses.loc[idx,'Is Tap Bus'] = 1
                continue
            
    #Update the tap bus df with the buses that dont have line relays
    tap_buses = pd.concat([tap_buses, real_buses[real_buses["Is Tap Bus"] == 1]], ignore_index = True)
    # Remove tap buses on the way to the PCC (not applicable)
    tap_buses = tap_buses[~tap_buses["Branch"].str.contains("PCC", na=False)]
    # Remove all buses that are not real substations (buses without line relays)
    real_buses = real_buses[real_buses["Is Tap Bus"] == 0] 
    # Get the transmission line of study
    b1 = OlxObj.OLCase.findBUS(real_buses.iloc[0,1], real_buses.iloc[0,6])
    b2 = OlxObj.OLCase.findBUS(real_buses.iloc[0,2], real_buses.iloc[0,6])
    line_obj = OlxObj.OLCase.findLINE(b1, b2 , real_buses.iloc[0,3])
    #Update the output df
    rem_buses = real_buses.iloc[:,-3:]  

    # Add a column to include the impedance and length from the real substation bus
    tap_buses["Zmag"] , tap_buses["Length"] = 0.0, 0.0
    
    # Check if transmission line is radial
    remote_end_cnt = real_buses.shape[0]
    if remote_end_cnt == 1: 
        real_bus = OlxObj.OLCase.findBUS(real_buses.iloc[0,5], real_buses.iloc[0,6] )
        # Radial line: Loop thru all tap buses and find the farthest line end bus
        for idx, tap_row in tap_buses.iterrows():
            tap_bus = OlxObj.OLCase.findBUS(tap_row[5], tap_row[6] )
            typeConsi=[TC_LINE, TC_SWITCH]
            
            # Run zpath function to obtain the impedance distance from the real sub
            z_path = zpath(real_bus.HANDLE, tap_bus.HANDLE, typeConsi, tapSCAP=False)
            tap_buses.loc[idx, "Zmag"] = abs(z_path[0])
            tap_buses.loc[idx, "Length"]= z_path[2]
        # Now extract the end bus only (bus with Zpath from the real sub)
        end_bus_row = tap_buses[tap_buses["Zmag"] == tap_buses["Zmag"].max()]
        end_bus_row = end_bus_row[["Bus Name","Bus kV", "Is Tap Bus"]]
        # Concatenate the real bus and the line end bus
        rem_buses = pd.concat([rem_buses, end_bus_row], ignore_index = True)
        
    #Convert the remote bus dataframe list to a python list of Olx objects
    rem_buses_obj = []
    for idx, row in rem_buses.iterrows():
        rem_buses_obj.append(OlxObj.OLCase.findBUS(row[0], row[1]))
        
    # both output vairables must be a list of Olx objects
    return rem_buses_obj, [line_obj]

def getRemoteTerminals_str(br_res,bus_res):
    sres = ""
    for i in range(len(br_res)):
        sres += "\n" + str(i+1).ljust(5)+ " Branch: "+ fullBranchName(br_res[i])+"\n"
        if len(bus_res[i])==0:
            sres += "\t" + str(len(bus_res[i])) + " remote terminal (branch out of service)\n"
        else:
            sres += "\t" + str(len(bus_res[i])) + " remote terminals:\n"

        for j in range(len(bus_res[i])):
            if len(bus_res[i])>1:
                sres += "\t\t" + str(j+1) + " " + fullBusName(bus_res[i][j]) + "\n"
            else:
                sres += "\t\t" + fullBusName(bus_res[i][j]) + "\n"
    return sres
 
def get_upstreamSubs(bus):
    '''
    This function runs through the upstream buses searching for the remote end. 
    It returns two lists of remote buses and their respective line as objects 
    '''
    # Listing here to try it later: tapLineTool
    
    rem_ends = [] 
    line_lst = []
    buspath = np.array([0]*3, ndmin = 2)
    # Determine the area of study case type
    caseofstudy = get_studycase(bus)    
    if caseofstudy == 1:
        # Runs through the upstream buses searching for the remote end
        branch_lst = list(set(bus.LINE + bus.SWITCH))
        for br in branch_lst:
            line_lst.append(br.NAME.strip())
            #rem_terminals = getRemoteTerminals(ln, 'TC_LINE')
            rem_terminal = OlxObj.OLCase.findTERMINAL(bus, br) # find the remote TERMINAl by BUS and EQUIPMENT
            if rem_terminal.BUS1.GUID == bus.GUID:
                rem_bus = rem_terminal.BUS2
            else :
                rem_bus = rem_terminal.BUS1
            
            # Skip if the line is out of service or representing a NO switch
            if rem_terminal.flag == 2 :
                continue                    # Skip to the next iteration (next line attached to the transmission bus)  
            elif '[SWITCH]' in br.toString():
                if br.stat == 0:            # If it is a NO switch
                    continue
            
            # List junction buses
            # [Bus Name | Visited Times | Is Junction Bus]
            arr_row = np.array([rem_bus.toString(), 0, False])
            buspath = np.concatenate((buspath, arr_row), axis=0)
            if len(rem_bus.LINE) > 2:
               buspath[-1,2] = True    
            
            # Loop thru upstream tap buses until reaching to the remote substation
            keep_search = True
            visit_cnt = 0
            while keep_search:                        
                # Real substations are modeled as buses with relay groups on all connected lines
                # This configuration constitutes case of study 3
                if get_studycase(rem_bus) == 3:
                    rem_ends.append(rem_bus)
                    keep_search = False
                    break
                
                # If the bus has been visited twice and is not case 3, go back to the upstream junction bus 
                elif    buspath[-1,1] == 2 :
                    rem_ends.append(rem_bus)
                    keep_search = False
                    for path_bus in reversed(buspath):
                        # Check if it is a junction bus and if also hasn't been visited twice
                        if path_bus[2] and path_bus[1] <2:
                              rem_bus =  OlxObj.OLCase.findBUS(path_bus[0])
                
                else:
                    visit_cnt += 1
                    for new_ln in rem_bus.LINE:
                        if new_ln.GUID != br.GUID:
                            rem_ln = new_ln
                            break
                    # Get the next upstream bus 
                    rem_terminal = OlxObj.OLCase.findTERMINAL(rem_bus,rem_ln) # find the remote TERMINAl by BUS and EQUIPMENT
                    if rem_terminal.BUS1.GUID == rem_bus.GUID:
                        rem_bus = rem_terminal.BUS2
                        buspath.append([rem_bus.toString(), 0, False])
                        if len(rem_bus.LINE) > 2:
                           buspath[-1,2] = True
                    else :
                        rem_bus = rem_terminal.BUS1
                        buspath.append([rem_bus.toString(), 0, False])
                        if len(rem_bus.LINE) > 2:
                           buspath[-1,2] = True
                        
        'Append the distribution substation to the remote end list in case only one remote end has been identified. \
        This case constitutes a radial transmission line configuration that likely terminates at the distribution station. \
        Otherwise, the logic above must have identified at least 2 remote terminals    '
        if len(rem_ends) == 1: 
            rem_ends.append(bus)
        
        
    elif caseofstudy == 2:
        print('Gotta work on this')

        
    else:
        print('Area of study Case 3')
        rem_ends.append(bus)
    return rem_ends, line_lst

def zpath(bus1_hnd, bus2_hnd, typeConsi, tapSCAP=False):
    """
   Find the closest path between two buses and compute total series impedance and length.
   
   Args:
       bus1: Handle of the starting bus
       bus2: Handle of the ending bus
       typeConsi: List of equipment types to consider in the path
                   typeConsi=[TC_LINE, TC_SWITCH, TC_SCAP]
       tapSCAP: Whether to include SCAP branches even if no tap bus

   Returns:
       z1: Positive sequence impedance (complex)
       z0: Zero sequence impedance (complex)
       length: Total physical length of the path
   """
    from OlxAPIConst import TC_BRANCH, BR_nBus2Hnd
    # Get all branches connected to bus1
    branches = OlxAPI.GetBusEquipment(bus1_hnd, TC_BRANCH)
    valid_paths = []

    for br in branches:
       try:
           # Find all paths starting from this branch
           paths = lineComponents_0(br, bus2_hnd, typeConsi, tapRecursive=True, tapSCAP=tapSCAP)
           for path in paths:
               # Check if path ends at bus2
               last_branch = path[-1]
               end_bus = getEquipmentData([last_branch], BR_nBus2Hnd)[0]
               if end_bus == bus2_hnd:
                   valid_paths.append(path)
       except Exception:
           continue

    if not valid_paths:
       raise Exception(f"No valid path found between bus {bus1_hnd} and bus {bus2_hnd}")

    # Choose the shortest path (by length)
    path_lengths = [linez(path)[2] for path in valid_paths]
    min_index = path_lengths.index(min(path_lengths))
    best_path = valid_paths[min_index]

    # Compute impedance and length
    z1, z0, length = linez(best_path)
    zpath = [z1, z0, length]
    return zpath


def get_zapp(rem_ends, monitored_lines, dg_outages, k0mag, k0ang, cesir_num):
    '''
    This function loops through the remote terminals specified by the user applying fault on the opposite remote ends.
    The impedance phasors from the local terminal are recorded on the monitored lines.

    Parameters
    ----------
    rem_ends : LIST
        List of bus objects identified as the remote terminals of a transmission line.
    monitored_lines : LIST
        List of branch itens [BUS1, BUS2, CID]
        The BUS object indicates the orientation from where the line branch phasors should be acquired.

    Returns
    -------
    dist_results: LIST
        Result table format:
        | Fault | Fault Type | Faulted Bus | Metered Bus | Zapp | Zang | 

    '''

    # Result table format:
    # | Fault | Fault Type | Faulted Bus | Local Bus | Zapp | Zang |  N-1 |
    dist_result = []
    fault_lst = ['3LG', '1LG:A']
    for fault_type in fault_lst:
        for k, rem_bus in enumerate(rem_ends):
            # Read the voltage and currents from the other remote end(s)
            for local_bus in rem_ends:
                if local_bus.GUID != rem_bus.GUID:
                    
                    # # Define the outage list at the local bus
                    # outages = OlxObj.OUTAGE(option='ALL')
                    # # Identify Existing XFMRs at the PCC bus to remove from the outage list
                    # wanted_outages = ['LINE','XFMR','XFMR3','SERIESRC','SHIFTER','SWITCH']
                    # outages.build_outageLst(obj=local_bus, tiers=1,wantedTypes=wanted_outages)       # Only one tier wanted   
                    
                    # N-1 at the local terminal 
                    for n, out in enumerate(local_bus.terminal):
                        is_sysnormal = False
                        # Find actual object. TERMINAL does not support changeData/postData
                        if out.toString()[-1] == 'L':                      
                            out = OlxObj.OLCase.findLINE(out.BUS1, out.BUS2, out.CID) 
                            # Skip to the next iteration if the branch is the line of study
                            study_ln = OlxObj.OLCase.findLINE(monitored_lines[0][0], monitored_lines[0][1], monitored_lines[0][2]) 
                            
                            # Skip when looping thru the line of study and run the system normal
                            if out.NAME == study_ln.NAME:
                                is_sysnormal = True 
                                
                                
                            
                        elif out.toString()[-1] == 'T':
                            out = OlxObj.OLCase.findXFMR(out.BUS1, out.BUS2, out.CID)
                        elif out.toString()[-1] == 'W':
                            out = OlxObj.OLCase.findSWITCH(out.BUS1, out.BUS2, out.CID)
                        elif out.toString()[-1] == 'X':
                            out = OlxObj.OLCase.findXFMR3(out.BUS1, out.BUS2, out.CID)
                        else:
                            
                            print('To be continued')
                            print('Find the object type of: ' + out.toString())
      
                        
                        # # Define the outage list at the local bus
                        outages = OlxObj.OUTAGE(option='ALL')
                        outages.add_outageLst(out) if is_sysnormal == False else outages.reset_outageLst()
                        # Restore shunt for all other cases
                        out_shunt(1, cesir_num) 
                        # Apply a bus fault at remote end k
                        fault = OlxObj.SPEC_FLT.Classical(obj=rem_bus,fltApp='BUS',fltConn= fault_type,Z=[0.0,0.0], outage=outages) 
                        OlxObj.OLCase.simulateFault(fault,clearPrev=1)  
                        res = OlxObj.FltSimResult[-1]  
                        # # Run the baseline case with DG out of service and no Transmission outages
                        # if is_sysnormal :
                        #     # Append the DG elements to the outages list
                        #     for idx, dg_out in enumerate(dg_outages.outageLst):
                        #         if ('[LINE]' not in dg_out.toString() ) and ('Exist' not in dg_out.toString()):
                        #             outages.add_outageLst(dg_out)
                        #     # Outage shunt
                        #     out_shunt(2, cesir_num)                                          
                        #     # Set up baseline fault case        
                        #     baseline_fault = OlxObj.SPEC_FLT.Classical(obj=rem_bus,fltApp='BUS',fltConn= fault_type,Z=[0.0,0.0], outage=outages) 
                        #     OlxObj.OLCase.simulateFault(baseline_fault,clearPrev=0)  
                        #     baseline_res = OlxObj.FltSimResult[-1]  
                        
                        # Identify the monitored line branch
                        for mtr_lst in monitored_lines:
                            if mtr_lst[0].GUID ==  local_bus.GUID:             
                                # ln = OlxObj.OLCase.findTERMINAL(local_bus, mtr_lst[1], 'LINE', mtr_lst[2])
                                ln = OlxObj.OLCase.findTERMINAL(local_bus, mtr_lst[1],  mtr_lst[2], 'L')
                            elif mtr_lst[1].GUID ==  local_bus.GUID:             
                                # ln = OlxObj.OLCase.findTERMINAL(local_bus, mtr_lst[0], 'LINE', mtr_lst[2])
                                ln = OlxObj.OLCase.findTERMINAL(local_bus, mtr_lst[0], mtr_lst[2], 'L')
                            else:
                                ln = None
                                
                            if ln:                            
                                # Read the voltage and current phasors (Refer to the RESULT_FLT class)
                                va_phasor = res.voltage(local_bus)[0] * 1e3               # Volts
                                vb_phasor = res.voltage(local_bus)[1] * 1e3               # Volts
                                ia_phasor = res.current(ln)[0]
                                ib_phasor = res.current(ln)[1]
                                i0_phasor = res.currentSeq(ln)[0]               # This is NOT 3I0                                    
                        
                                # Calculate the app impedance phasor (AB loop)
                                if abs(ia_phasor - ib_phasor) < 0.1:
                                    zab = 99999                                     
                                else:
                                    zab = (va_phasor - vb_phasor) / (ia_phasor - ib_phasor)     # Ohms                                    
                                if abs(ia_phasor ) < 0.1:
                                    zag = 99999                                    
                                else:                                    
                                    # Calculate k0
                                    k0_phasor = k0mag * (np.cos(k0ang) + 1j * np.sin(k0ang))     
                                    zag = va_phasor  / (ia_phasor - 3 * i0_phasor * k0_phasor)     # Ohms                                    
                                # Store the fault results to the result list
                                sys_condition = 'N-1: ' + out.toString() if is_sysnormal == False else 'System Normal'
                                # Append the app impedance results
                                if fault_type == '3LG':
                                    zapp = zab 
                                else: 
                                    zapp = zag
                                    
                                # Skip if zapp is inf as this is an unrealistic N-1 case
                                if abs(zapp) < 1000:
                                    dist_result.append( [k , fault_type , rem_bus.NAME, local_bus.NAME , round(abs(zapp), 3), round(np.angle(zapp, deg=True), 2), sys_condition])
                                
                                # Append the simulation results if under the system normal configuration turning on/off the existing and future generation                                
                                if is_sysnormal:
                                    # Append and DG elements to the outages list
                                    for idx, dg_out in enumerate(dg_outages.outageLst):
                                        if ('[LINE]' not in dg_out.toString() ) and ('CESIR' in dg_out.TAGS):     # Find only those non-line elements modeled for the CESIR study to be outaged
                                            outages.add_outageLst(dg_out)
                                    # Outage shunt
                                    out_shunt(2, cesir_num)    
                                      
                                    # Set up baseline fault case        
                                    baseline_fault = OlxObj.SPEC_FLT.Classical(obj=rem_bus,fltApp='BUS',fltConn= fault_type,Z=[0.0,0.0], outage=outages) 
                                    OlxObj.OLCase.simulateFault(baseline_fault,clearPrev=0)  
                                    baseline_res = OlxObj.FltSimResult[-1]  
                                    # Read the voltage and current phasors (Refer to the RESULT_FLT class)
                                    va_phasor_bsl = baseline_res.voltage(local_bus)[0] * 1e3               # Volts
                                    vb_phasor_bsl = baseline_res.voltage(local_bus)[1] * 1e3               # Volts
                                    ia_phasor_bsl = baseline_res.current(ln)[0]
                                    ib_phasor_bsl = baseline_res.current(ln)[1]
                                    i0_phasor_bsl = baseline_res.currentSeq(ln)[0]               # This is NOT 3I0
                                    if abs(ia_phasor_bsl - ib_phasor_bsl) < 0.1:
                                        zab_bsl = 99999
                                    else:
                                        zab_bsl = (va_phasor_bsl - vb_phasor_bsl) / (ia_phasor_bsl - ib_phasor_bsl)     # Ohms
                                    if abs(ia_phasor_bsl ) < 0.1:
                                        zag_bsl = 99999
                                    else:
                                        zag_bsl = va_phasor_bsl  / (ia_phasor_bsl - 3 * i0_phasor_bsl * k0_phasor)     # Ohms
                                    if fault_type == '3LG':
                                        zapp_bsl = zab_bsl 
                                    else: 
                                        zapp_bsl = zag_bsl                                          
                                    dist_result.append( [k , fault_type , rem_bus.NAME, local_bus.NAME , round(abs(zapp_bsl), 3), round(np.angle(zapp_bsl, deg=True), 2), 'Baseline'])
                                
                                    # Append the scenario of when only existing/queued ahead DG is running (not the proposed DG) under the system normal 
                                    outages.reset_outageLst()
                                    for idx, dg_out in enumerate(dg_outages.outageLst):
                                        if ('[LINE]' not in dg_out.toString() ) and ('Exist' not in dg_out.toString()):         # Find only those non-line elements modeled for the future DG GSU only (Not Existing) study to be outaged
                                            outages.add_outageLst(dg_out)
                                            
                                    # Outage shunt
                                    out_shunt(2, cesir_num)    
                                      
                                    # Set up the fault case of existing DG on but future DG off       
                                    new_dg_off_fault = OlxObj.SPEC_FLT.Classical(obj=rem_bus,fltApp='BUS',fltConn= fault_type,Z=[0.0,0.0], outage=outages) 
                                    OlxObj.OLCase.simulateFault(new_dg_off_fault,clearPrev=0)  
                                    new_dg_off_res = OlxObj.FltSimResult[-1]  
                                    # Read the voltage and current phasors (Refer to the RESULT_FLT class)
                                    va_phasor_bsl = new_dg_off_res.voltage(local_bus)[0] * 1e3               # Volts
                                    vb_phasor_bsl = new_dg_off_res.voltage(local_bus)[1] * 1e3               # Volts
                                    ia_phasor_bsl = new_dg_off_res.current(ln)[0]
                                    ib_phasor_bsl = new_dg_off_res.current(ln)[1]
                                    i0_phasor_bsl = new_dg_off_res.currentSeq(ln)[0]               # This is NOT 3I0
                                    if abs(ia_phasor_bsl - ib_phasor_bsl) < 0.1:
                                        zab_bsl = 99999
                                    else:
                                        zab_bsl = (va_phasor_bsl - vb_phasor_bsl) / (ia_phasor_bsl - ib_phasor_bsl)     # Ohms
                                    if abs(ia_phasor_bsl ) < 0.1:
                                        zag_bsl = 99999
                                    else:
                                        zag_bsl = va_phasor_bsl  / (ia_phasor_bsl - 3 * i0_phasor_bsl * k0_phasor)     # Ohms
                                    if fault_type == '3LG':
                                        zapp_bsl = zab_bsl 
                                    else: 
                                        zapp_bsl = zag_bsl                                          
                                    dist_result.append( [k , fault_type , rem_bus.NAME, local_bus.NAME , round(abs(zapp_bsl), 3), round(np.angle(zapp_bsl, deg=True), 2), 'Existing'])
                                    
    return dist_result

def open_olr(fp, cesir_num = None):
    start_time = time.time()
    case_open = False
    if cesir_num != None:
        try: 
            case_path = fp +"\\CESIR_"+ str(cesir_num) + "_NEW.OLR"
            OlxObj.OLCase.open(case_path,readonly=1)
            version = OlxAPI.BuildNumber()
            print('Oneliner case open successfully. Build version: ', str(version))
            
            # Set system parameters
            sysParams = OlxObj.OLCase.setSystemParams({'fSmallX': '0.0002'})
            OlxObj.OLCase.setSystemParams({'nPrefaultV':0, 'nGenILimitOption':1})
            #Update log
            msg = 'load the oneliner model'         
            update_log(time.time() - start_time, msg, fp)
            
            case_open = True
        except:
            #Update log
            msg= 'attempt to load the oneliner case. Make sure to select the project folder or try closing the model prior to running the study'            
            update_log(time.time() - start_time, msg, fp)
            #Exit Application
            sys.exit(0)

    return case_open

def open_report(fp, cesir_num = None):
    start_time = time.time()
    wb_read = [] 
    wb_write = []
    if cesir_num != None:
        try: 
            # fp = os.getcwd()                                                 # No longer needed
            # Locate the xlsm file in the current dir containint the project number
            all_files = os.listdir(fp)
            for filename in all_files:
                if str(cesir_num) in filename.lower()  and filename.lower().endswith('.xlsm'):
                    report_fp = fp + '\\'  + filename             
                    
            # Open oneliner case 
            wb_read = load_workbook(report_fp, data_only=True, read_only = True)
            wb_write = load_workbook(report_fp, keep_vba=True, data_only=False, keep_links= False)
            print('Report opened successfully')
            
        except:
            print('Failed to open report')
            msg = 'attempt to load the report. Make sure to select the project folder or try closing the file prior to running the study'
            update_log(time.time() - start_time, msg, fp)
            sys.exit(0)
            
    end_time = time.time()
    msg = 'load the CESIR report'
    update_log(end_time - start_time, msg, fp)
    return wb_read, wb_write

def update_log(runtime, step, fp=None):
    
    updated = False
    #Get the filepath directory, if provied
    if not fp:
        fp = os.getcwd()
    now = time.ctime()
    # now_formatted = time.strftime("%Y %m %d %H %M", time.strptime(now))
    now_formatted = time.strftime("%Y %m %d ", time.strptime(now))
    # Generate log filename based on the current date/time
    # filename = 'CESIR_' + cesir_num + '_runtimelog_'
    filename = 'runtimelog_'
    for idx, txt in enumerate(now_formatted.split()):
        if idx < len(now_formatted.split()) -1:
            filename = filename + txt + '_'
        else:
            filename = filename + txt + '.txt'
    
    # filepath
    filepath = fp + '\\' + filename
    
    #Generate log message
    if (runtime/60) > 1:   
        # If runtime is greater than 1 minute, write log in minutes             
        log = "Elapsed time to " + step +  ": " + str(round(runtime/60, 4)) + " minutes \n"
    else: 
        log = "Elapsed time to " + step + ": "  + str(round(runtime,4)) + " seconds \n"
    
    try :
        # Log run time 
        with open(filepath, 'a') as file:                         # Open file for writing in append mode
            # Write the text content to the file
            file.write(log)
        
        # Updated log file?
        updated = True
    except:
        print('Could not update the runtime log file')
        
    return updated

def write_report(fp, cesir_num, bus_thev, sub_faults, cb_data, sub_faults_eor, res_dgfov, res_tgfov, sub_xfmr_conn,  res_genbackfeed, dist_settings, dist_result, is_expressfeed):
# def write_report( sub_faults, cb_data):
    '''
    This function write all simulated results to the CESIR report.
    and skips through screens that generated empty results
    '''   
    report_updated = False
    start_time = time.time()
    # Load the blank report 
    wb_read , wb_write = open_report(fp, cesir_num) 
    # cesir_fp = fp +"\\CESIR_" + str(cesir_num) +"_Report.xlsm"
    # cesir_wb_write = load_workbook(cesir_fp, keep_vba=True, data_only=False, keep_links= False)  
    ws = wb_write['SP&C'] 
    ws_read = wb_read['TECH REVIEW - DP ONLY'] 
    
    # Write substation Thevenin values in Ohms
    R1_coord = wb_write.defined_names['SUB_R1'].value.split('!')[1]            #Get the cell address of the named Thevenin R1
    ws[R1_coord] = round(bus_thev[0].real,5)
    X1_coord = wb_write.defined_names['SUB_X1'].value.split('!')[1]            #Get the cell address of the named Thevenin R0
    ws[X1_coord] = round(bus_thev[0].imag,5)
    R0_coord = wb_write.defined_names['SUB_R0'].value.split('!')[1]            #Get the cell address of the named Thevenin X1
    ws[R0_coord] = round(bus_thev[2].real,5)
    X0_coord = wb_write.defined_names['SUB_X0'].value.split('!')[1]            #Get the cell address of the named Thevenin X0
    ws[X0_coord] = round(bus_thev[2].imag,5)   
    
    # Copy the thevenin data over to the SP&C tab 
    # Write PCC Thev impedance to the SP&C tab in OHMS
    pccR1_coord = wb_write.defined_names['PCC_R1'].value.split('!')[1]             #Get the cell address 
    ws[pccR1_coord] = ws_read['H657'].value
    pccX1_coord = wb_write.defined_names['PCC_X1'].value.split('!')[1]             #Get the cell address 
    ws[pccX1_coord] = ws_read['H658'].value
    pccR0_coord = wb_write.defined_names['PCC_R0'].value.split('!')[1]             #Get the cell address 
    ws[pccR0_coord] = ws_read['H659'].value
    pccX0_coord = wb_write.defined_names['PCC_X0'].value.split('!')[1]             #Get the cell address 
    ws[pccX0_coord] = ws_read['H660'].value
    
    # Write EOR Thev impedance to the SP&C tab in PER UNIT
    eorR1_coord = wb_write.defined_names['EOR_R1'].value.split('!')[1]             #Get the cell address 
    ws[eorR1_coord] = ws_read['H665'].value
    eorX1_coord = wb_write.defined_names['EOR_X1'].value.split('!')[1]             #Get the cell address 
    ws[eorX1_coord] = ws_read['H666'].value
    eorR0_coord = wb_write.defined_names['EOR_R0'].value.split('!')[1]             #Get the cell address 
    ws[eorR0_coord] = ws_read['H667'].value
    eorX0_coord = wb_write.defined_names['EOR_X0'].value.split('!')[1]             #Get the cell address 
    ws[eorX0_coord] = ws_read['H668'].value
    
    
    # Write substation bus fault currents to the report
    if (sub_faults != None).all():
        
        cell_rnum = 208
        # Write 3PH faults
        ws['K'+str(cell_rnum+0)].value = round(sub_faults[0,0],2)
        ws['K'+str(cell_rnum+1)].value = round(sub_faults[1,0],2)
        ws['K'+str(cell_rnum+2)].value = round(sub_faults[2,0],2)
        # Write 1PH faults
        ws['M'+str(cell_rnum+0)].value = round(sub_faults[0,1],2)
        ws['M'+str(cell_rnum+1)].value = round(sub_faults[1,1],2)
        ws['M'+str(cell_rnum+2)].value = round(sub_faults[2,1],2)
    
    #Write CB data
    if len(cb_data)>0:          
        row = 219
        sub_bus_kv = cb_data[0].BUS.KV
        
        for idx, cb in enumerate(cb_data):  
            cell = 'C' + str(row)                       # Switch number column            
            ws[cell] = cb.NAME 
            cell = 'F' + str(row)                       # Type column 
            ws[cell] = cb.MEMO
            cell = 'I' + str(row)                       # Interrupting Rating column 
            # Calculate the actual interrupting rating based on MVA and k factor
            intrp_rating = float(cb.INTRATING)            
            if cb.RATINGTYPE == 1:                # Rating type: 0- symmetrical current basis;1- total current basis; 2- IEC
                # https://www.siemens.com/us/en/products/energy/techtopics/techtopics-04.html
                kVmax = cb.RATEDKV
                k_factor = cb.K
                kV_limit = kVmax/k_factor
                i_rated = intrp_rating/(np.sqrt(3) * kVmax) * 1e3
                if sub_bus_kv < kV_limit:
                    intrp_rating =  k_factor * i_rated
                else:
                    intrp_rating =  i_rated * (kVmax/sub_bus_kv)
            
            ws[cell] = round(intrp_rating, 2)
            # increment cb list row number
            row += 1
    
    # Write Ground Sensitivity Results
    if sub_faults_eor.size != 0 :
        
        if not is_expressfeed:
            #Slice the result array to split DG ON/OFF results
            gnd_sens_dgoff= sub_faults_eor[ sub_faults_eor[:,3] == "DG OFF" , :]
            gnd_sens_dgon= sub_faults_eor[ sub_faults_eor[:,3] == "DG ON" , :]
            # Write 3I0 for DG off
            ws['K261'] = round(max(gnd_sens_dgoff[:,2].astype(float)), 2)
            # Write 3I0 for DG on
            ws['K262'] = round(max(gnd_sens_dgon[:,2].astype(float)), 2)
            
            #Write the relay 51G setting
            if not isinstance(max(sub_faults_eor[:,1]) , str):
                ws['K259'] = round(float(max(sub_faults_eor[:,1])),2)
        else:
            ws['K273'] = "N/A"
      
        
    # Write DGFOV  Results
    if res_dgfov :                              #Type(res_dgfov) = list
       if  not is_expressfeed:
           dgfov_rng = list(ws['E291':'H293'] )
           for row, dgfov_row in enumerate(dgfov_rng):           
               for col, cell in enumerate(list(dgfov_row)):
                   cell.value = res_dgfov[row][col]                   # Update cell value with the DGFOV array results
       else:
            ws['K295'] = "N/A"
            ws['K299'] = "N/A"
            
        
    # Write TGFOV  Results
    if len(res_tgfov) >0 :
        # Write the voltage results
        res_tgfov = np.array(res_tgfov)
        tgfov_kv = res_tgfov[:, 2:4]                 # Slice the TGFOV result list to extract only the voltage values
        tgfov_kv_rng =  list(ws['I319':'J321'])  
        for row, tgfov_row in enumerate(tgfov_kv_rng):
            # Check the total results
            if row < len(tgfov_kv): 
                for col, cell in enumerate(list(tgfov_row)):
                    cell.value = round(float(tgfov_kv[row][col]), 4) 
        # Write the substation names
        tgfov_subs = res_tgfov[:, 0]
        row = 319                                                   # Stating row of TGFOV for substation names
        for idx, kv in enumerate(tgfov_subs):
            cell = 'G' + str(row + idx)
            ws[cell].value = tgfov_subs[idx]
        # Write the Transmission line data
        try:
            ws['K313'].value = sub_xfmr_conn[0]                          # High side xfmr winding connection
            ws['K314'].value = sub_xfmr_conn[1]                             # Low side xfmr winding connection
            ws['K315'].value = round(float(res_tgfov[0,1]),1)       # Transmission kV level
        except:
            #Tap Bus
           ws['K313'].value = 'N/A'                                # High side xfmr winding connection
           ws['K314'].value = 'N/A'                                # Low side xfmr winding connection
           ws['K315'].value = round(float(res_tgfov[0,1]),1)       # Transmission kV level 
        
    
    # Write Gen Backfeed Results
    if (res_genbackfeed != None).all() and not is_expressfeed:
        check_list = ['3LG', '1LG:A']
        protdev_cnt = res_genbackfeed.shape[0]/2
        #Get the cell address of the cnt of prot devices
        coord = wb_write.defined_names['up_dev_num'].value.split('!')[1]           
        ws[coord].value = protdev_cnt
        #Get stating cell from the prot dev list
        cell_rnum = 342
        # Loop thru phase  or ground settings/results
        cnt=0
        for check in check_list:
            genbackfeed_check = res_genbackfeed[res_genbackfeed[:,0] == check, :]
            sub_ocpu = genbackfeed_check[ np.argmax(genbackfeed_check[:,2]) , 2] 
            backfeed = genbackfeed_check[ np.argmax(genbackfeed_check[:,3])  ,3]
            # Write values to the report
            if check == '3LG':
                if sub_ocpu != '':
                    ws['I'+str(cell_rnum + cnt)].value = round(float(sub_ocpu),2)       # Feeder phase overcurrent pickup value 
                    ws['L354'].value = round(float(backfeed),2)                     # DG fault current contribution backfeeding the substation

            else:
                if sub_ocpu != '':
                    ws['J'+str(cell_rnum + cnt-1)].value =  round(float(sub_ocpu),2)  # Feeder ground overcurrent pickup value 
                    ws['L355'].value = round(float(backfeed),2)                     # DG 3I0 fault current contribution backfeeding the substation
            # Increment prot dev count integer
            cnt +=1
    
    # Write Apparent impedance results
    if (dist_result != None).all() and len(dist_result)>0:
        dist_settings = np.array(dist_settings)
        # Phase/Ground distance check
        check_list = ['3LG', '1LG:A']
        for fault_type in check_list:
            #Slice the distance result data to contain only results for the fault type
            dist_check_flt = dist_result[ dist_result[:,1] == fault_type , :]
            # Local Terminal Results
            for rem_busname in set(np.unique(dist_check_flt[:, 3])):                 
                # Case proposed DG out of service
                dist_check  = dist_check_flt[dist_check_flt[:,3].astype(str) == rem_busname , :] 
                # Remove cases where impedances fall outside of the first quadrant
                dist_check  = dist_check[dist_check[:,5].astype(float) < 90  , :] 
                # Get the zapp from the system normal case with DG off (baseline)
                bsl_row = dist_check[dist_check[:,6] == 'Baseline']
                if bsl_row.shape[0] >0:
                    zapp_bsl = bsl_row[0,4] 
                    zang_bsl = bsl_row[0,5] 
                else:
                    zapp_bsl = -1
                    zang_bsl = -1 
                    
                # Get the zapp from the system normal case with DG on
                sys_normal_row = dist_check[dist_check[:,6] == 'System Normal']
                if sys_normal_row.shape[0] > 0:
                    sys_norm_zapp = sys_normal_row[0,4] 
                    sys_norm_zang = sys_normal_row[0,5]
                else: 
                    sys_norm_zapp = -1
                    sys_norm_zang = -1
                    
                # Get the zapp from the system normal case with only existing DG on (existing)
                exs_row = dist_check[dist_check[:,6] == 'Existing']
                if exs_row.shape[0] > 0:                    
                    zapp_existing = exs_row[0,4] 
                    zang_existing = exs_row[0,5] 
                else:
                    zapp_existing = -1
                    zang_existing = -1
                # row_sysnorm = np.where(dist_check[dist_check[:,6] == 'System Normal']) 
                # Get the index of the worst case (greatest app impedance with DG in-service)
                row = np.argmax(dist_check[:,4]) if np.size(dist_check) != 0 else row -1
                
                # Write results to the report
                terminal = dist_check[row, 3] 
                dist_phase = dist_settings[dist_settings[:,1] == 'Phase' , :]
                dist_ground = dist_settings[dist_settings[:,1] == 'Ground' , :]
                if fault_type == '3LG' and dist_phase.shape[0] >0 and row != -1:
                    
                    if rem_busname == np.unique(dist_check_flt[:, 3])[0] :   
                        cell_rnum = 363
                        ws['K'+str(cell_rnum)].value = dist_check[row, 3]               #Substation of study
                        # Skip one row for the Zapp (Mag | Ang) header
                        ws['K'+str(cell_rnum+2)].value = zapp_bsl                         # Zapp mag (baseline)
                        ws['L'+str(cell_rnum+2)].value = zang_bsl                         # Zapp angle (baseline)
                        ws['K'+str(cell_rnum+3)].value = zapp_existing                    # Zapp mag (existing)
                        ws['L'+str(cell_rnum+3)].value = zang_existing                    # Zapp ang (existing)
                        ws['K'+str(cell_rnum+4)].value = sys_norm_zapp                    # Zapp mag (sys normal)
                        ws['L'+str(cell_rnum+4)].value = sys_norm_zang                    # Zapp ang (sys normal)
                        ws['K'+str(cell_rnum+5)].value = dist_check[row, 4]               # Zapp (N-1)
                        ws['L'+str(cell_rnum+5)].value = dist_check[row, 5]               # Zangle            
                        ws['O'+str(cell_rnum+5)].value = dist_check[row, 6]     # Contingency
                        # Write the relay settings information
                        if len(dist_phase[dist_phase[:,0] == terminal  , 5]) >1:
                            ws['K'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 5][0])         # Distance reach
                            ws['L'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 6][0])         # Relay MTA
                            ws['M'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 5][1])         # Distance reach
                            ws['N'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 6][1])         # Relay MTA    
                            ws['O'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 3][1]) + ' Backup Relay'       # second distance relay model
                        else:
                            ws['K'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 5][0])        # Distance reach
                            ws['L'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 6][0])         # Relay MTA
                        
                    elif row != -1:
                        cell_rnum = 378
                        ws['K'+str(cell_rnum)].value = dist_check[row, 3]               #Substation of study
                        # Skip one row for the Zapp (Mag | Ang) header
                        ws['K'+str(cell_rnum+2)].value = zapp_bsl                         # Zapp mag (baseline)
                        ws['L'+str(cell_rnum+2)].value = zang_bsl                         # Zapp angle (baseline)
                        ws['K'+str(cell_rnum+3)].value = zapp_existing                    # Zapp mag (existing)
                        ws['L'+str(cell_rnum+3)].value = zang_existing                    # Zapp ang (existing)
                        ws['K'+str(cell_rnum+4)].value = sys_norm_zapp                    # Zapp mag (all DG in-service)
                        ws['L'+str(cell_rnum+4)].value = sys_norm_zang                    # Zapp ang (all DG in-service)
                        ws['K'+str(cell_rnum+5)].value = dist_check[row, 4]               # Zapp (N-1)
                        ws['L'+str(cell_rnum+5)].value = dist_check[row, 5]               # Zangle            
                        ws['O'+str(cell_rnum+5)].value = dist_check[row, 6]     # Contingency
                        # Write the relay settings information
                        if len(dist_phase[dist_phase[:,0] == terminal  , 5]) >1:
                            ws['K'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 5][0])         # Distance reach
                            ws['L'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 6][0])         # Relay MTA
                            ws['M'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 5][1])         # Distance reach
                            ws['N'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 6][1])         # Relay MTA    
                            ws['O'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 3][1]) + ' Backup Relay'       # second distance relay model
                        else:
                            ws['K'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 5][0])        # Distance reach
                            ws['L'+str(cell_rnum+6)].value = str(dist_phase[dist_phase[:,0] == terminal  , 6][0])         # Relay MTA
                
                elif fault_type == '1LG:A' and dist_ground.shape[0] >0 :
                     
                    if rem_busname == np.unique(dist_check_flt[:, 3])[0]  and row != -1:
                        k0_mag = dist_ground[dist_ground[:,0] == terminal  , 7].astype(float).astype(str)[0]   #take the first value if multiple matches
                        k0_ang = dist_ground[dist_ground[:,0] == terminal  , 8].astype(float).astype(str)[0]   #take the first value if multiple matches
                        k0_str = k0_mag + " @ " +  k0_ang
                        cell_rnum = 394   
                        ws['K'+str(cell_rnum)].value = dist_check[row, 3]               #Substation of study 
                        ws['K'+str(cell_rnum+1)].value = k0_str                         # K0 factor
                        # Skip one row for the Zapp (Mag | Ang) header                                             
                        ws['K'+str(cell_rnum+3)].value = zapp_bsl                         # Zapp mag (baseline)
                        ws['L'+str(cell_rnum+3)].value = zang_bsl                         # Zapp angle (baseline)
                        ws['K'+str(cell_rnum+4)].value = zapp_existing                    # Zapp mag (existing)
                        ws['L'+str(cell_rnum+4)].value = zang_existing                    # Zapp ang (existing)
                        ws['K'+str(cell_rnum+5)].value = sys_norm_zapp                    # Zapp mag (all DG in-service)
                        ws['L'+str(cell_rnum+5)].value = sys_norm_zang                    # Zapp ang (all DG in-service)
                        ws['K'+str(cell_rnum+6)].value = dist_check[row, 4]               # Zapp (N-1)
                        ws['L'+str(cell_rnum+6)].value = dist_check[row, 5]               # Zangle            
                        ws['O'+str(cell_rnum+6)].value = dist_check[row, 6]               # Contingency
                        # Write the relay settings information
                        ws['K'+str(cell_rnum+7)].value = str(dist_phase[dist_phase[:,0] == terminal  , 5][0])        # Distance reach
                        ws['L'+str(cell_rnum+7)].value = str(dist_phase[dist_phase[:,0] == terminal  , 6][0])         # Relay MTA
                    
                    elif row != -1:
                        k0_mag = dist_ground[dist_ground[:,0] == terminal  , 7].astype(float).astype(str)[0]   #take the first value if multiple matches
                        k0_ang = dist_ground[dist_ground[:,0] == terminal  , 8].astype(float).astype(str)[0]   #take the first value if multiple matches
                        k0_str = k0_mag + " @ " +  k0_ang
                        cell_rnum = 410
                        ws['K'+str(cell_rnum)].value = dist_check[row, 3]               #Substation of study 
                        ws['K'+str(cell_rnum+1)].value = k0_str                         # K0 factor
                        # Skip one row for the Zapp (Mag | Ang) header                                             
                        ws['K'+str(cell_rnum+3)].value = zapp_bsl                         # Zapp mag (baseline)
                        ws['L'+str(cell_rnum+3)].value = zang_bsl                         # Zapp angle (baseline)
                        ws['K'+str(cell_rnum+4)].value = zapp_existing                    # Zapp mag (existing)
                        ws['L'+str(cell_rnum+4)].value = zang_existing                    # Zapp ang (existing)
                        ws['K'+str(cell_rnum+5)].value = sys_norm_zapp                    # Zapp mag (all DG in-service)
                        ws['L'+str(cell_rnum+5)].value = sys_norm_zang                    # Zapp ang (all DG in-service)
                        ws['K'+str(cell_rnum+6)].value = dist_check[row, 4]               # Zapp (N-1)
                        ws['L'+str(cell_rnum+6)].value = dist_check[row, 5]               # Zangle            
                        ws['O'+str(cell_rnum+6)].value = dist_check[row, 6]               # Contingency
                        # Write the relay settings information
                        ws['K'+str(cell_rnum+7)].value = str(dist_phase[dist_phase[:,0] == terminal  , 5][0])        # Distance reach
                        ws['L'+str(cell_rnum+7)].value = str(dist_phase[dist_phase[:,0] == terminal  , 6][0])         # Relay MTA
            

            
    try:
         cesir_fpnew = fp +"\\CESIR_" + str(cesir_num) +"_ReportNew.xlsm"
         wb_write.save(cesir_fpnew)
         
         #Update log 
         msg = 'write the results to the report'
         update_log(time.time() - start_time, msg, fp)
         
    except: 
        print('Could not save the values to a new CESIR report file')
        #Update log 
        msg = 'attempt to write the results to the report. Check report cell reference names'
        update_log(time.time() - start_time, msg, fp)
            
        

    return report_updated


def get_thevenin(fp, cesir_num, bus_name, bus_kv, ckt_num, is_expressfeed):
    start_time2 = time.time()           # start time variable 2 so it does not override the above function starttime
    # Get substation bus
    sub_bus = OlxObj.OLCase.findBUS(bus_name, bus_kv)
    if not sub_bus:
        msg = 'attempt to find the substation bus. Make sure to verify the bus kV and check for any misspelling on the bus name'
        update_log(time.time() - start_time2, msg, fp)
    
        
    print('Getting substation Thevenin impedance...')
    #Remove ckt of study if not express feed
    ckt_outage = OlxObj.OUTAGE(option='ALL') 
    if is_expressfeed:  
        ckt_outage = None
        end_bus = None                          # end bus obj must be assigned inside the build_model function after the creation of a new express feed ckt
        line_found = True
    else:
        line_found = False
        for ln in sub_bus.LINE:
            # Look up for existing tags
            line_name = ln.getData('NAME')
            try:
                line_num  = int(line_name)
            except:
                line_num = 0
                print("line number was not found!")
                
                
            if line_num == ckt_num and line_num != 0:
                line_found = True
                ckt_outage.add_outageLst(ln)
                end_bus = ln.getData('BUS2')                                        # Get the remote bus 
                if sub_bus.guid == end_bus.guid: 
                    # Bus 2 is not the end bus. 
                    # Update the end bus with BUS1
                    end_bus = ln.getData('BUS1')  
                # Rename end bus as EOR
                end_bus.NAME =  'EOR' 
                try:                                              
                    end_bus.postData()
                    break                           # line of study found. Breaking for loop
                except:
                    msg = 'There might be more than one terminal or the upstream line named with the same ckt id. Make sure to update the line name to an unique value'
                    update_log(time.time() - start_time2, msg, fp)
                    # Exit the application
                    sys.exit(0)
    
    if not line_found:
        msg = 'attempt to find the line of study. Make sure to add the line number to the branch name field in oneliner'
        update_log(time.time() - start_time2, msg, fp)
        # Exit the application
        sys.exit(0)
               
            
    #Apply sub bus fault and read the Thev values             
    ft_thev = OlxObj.SPEC_FLT.Classical(obj=sub_bus,fltApp='BUS',fltConn= '3LG',Z=[0.0,0.0], outage=ckt_outage) 
    OlxObj.OLCase.simulateFault(ft_thev,0)       
    bus_thev = OlxObj.FltSimResult[-1].Thevenin
    
    # Write the thevenin values in PER UNIT to the bus element class
    z_base = (bus_kv**2)/100        # standard 100 base MVA 
    sub_thev = element('BUS')
    sub_thev.z1 = complex(bus_thev[0].real, bus_thev[0].imag)/z_base
    sub_thev.z0 = complex(bus_thev[2].real, bus_thev[2].imag)/z_base
       
    return sub_thev, end_bus

##############################################################################
if __name__ == '__main__':
       
    #CESIR number
    cesir_num = 20168        
    # Specify the substation source bus
    bus_name = 'CHEMUNG'
    bus_kv = 12.5
    no_eor = True
    is_expressfeed = False
    
    # ckt_num = 510
    
    # Make Results directory 
    # Get working directory:
    # fp = 'C:\\Users\\U615205\\Documents\\IPP Impact Study\\CESIR Automation\\Scripts\\CESIR App'
    global fp
    fp = os.getcwd()
    result_dir = fp +"\\CESIR_"+ str(cesir_num) 
    try:
        os.mkdir(result_dir)
    except:
        print('Result directory exists')    

    # Open the oneliner model
    open_olr(fp, cesir_num)    
     
    # Get bus data
    # Make sure that the ckt of study has ckt_id = 1
    sub_bus, pcc_bus, eor_bus, outages, bus_thev = get_buses(fp, bus_name, bus_kv, cesir_num, no_eor)
    
    # Screen 1
    sub_faults, cb_data = equip_withstand(fp, cesir_num, sub_bus, pcc_bus, outages)

    # # Screen 2
    sub_faults_eor = gnd_detection(fp, cesir_num, sub_bus, pcc_bus, eor_bus)

    # Screen 3
    res_dgfov = run_dgfov(fp, cesir_num, sub_bus, pcc_bus, eor_bus)
    
    # Generation Backfeed
    res_genbackfeed = run_backfeed(fp, cesir_num, sub_bus, pcc_bus)
        
    # T-GFOV
    res_tgfov, sub_xfmr_conn = run_tgfov(fp, cesir_num, sub_bus, bus_kv)
    
    #Transmission Infeed 
    dist_settings, dist_result = run_infeed(fp, cesir_num, sub_bus, outages)
    
    # #Update report
    write_report(fp, cesir_num, bus_thev, sub_faults, cb_data, sub_faults_eor, res_dgfov, \
                 res_tgfov, sub_xfmr_conn, res_genbackfeed, dist_settings, dist_result, is_expressfeed)
    
     # close OneLiner case
    OlxObj.OLCase.close()
    print('Oneliner case closed')