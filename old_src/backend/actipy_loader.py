"""ActiPy 3.6.1 Java decoder and disk-backed chunked epoch reduction."""
from pathlib import Path
import os
import tempfile
import numpy as np
import pandas as pd
from .activity_mapping import attach_mapping_metadata, mapping_metadata, normalize_activity_signal_settings
from .activity_metrics import EpochPIMAccumulator, EpochZCMAccumulator, EpochTATAccumulator, StreamingMoments
from .raw_signal_processing import RawSignalProcessor, raw_signal_units, output_unit_factor
from .nonwear import raw_nonwear_detector


def load_raw_device(file_path, epoch_seconds=30, activity_mapping='auto', activity_signal_settings=None):
    try:
        from actipy import reader
    except ImportError as exc:
        raise ValueError('Install ActiPy 3.6.1 and Java on the backend before processing raw recordings.') from exc
    limit = float(os.getenv('ACTILAB_ACTIPY_MAX_FILE_MB', '0'))
    if limit > 0 and Path(file_path).stat().st_size > limit * 1024**2:
        raise ValueError(f'Raw file exceeds configured worker limit ({limit:g} MiB). Use the local backend or a larger worker.')
    # ActiPy 3.6.1 read_device() copies data.npy into a full-recording frame.
    # Reuse its decoder directly and retain only a read-only memory map.
    # This internal API is pinned; upgrades need fixture tests.
    with tempfile.TemporaryDirectory(prefix='actilab-actipy-') as directory:
        path = str(file_path)
        if path.lower().endswith('.gz'):
            path = reader.decompr(path, target_dir=directory)
        try:
            info = reader.java_read_device(path, directory, verbose=False)
        except Exception as exc:
            raise ValueError('ActiPy device decoding failed. Check Java, device format, available RAM/disk and the original file.') from exc
        records = np.load(Path(directory)/'data.npy', mmap_mode='r', allow_pickle=False)
        try:
            return reduce_decoded(records, info, file_path, epoch_seconds, activity_mapping, activity_signal_settings)
        finally:
            # Explicit close before TemporaryDirectory cleanup, including Windows.
            records._mmap.close()


def reduce_decoded(records, info, file_path, epoch_seconds=30, activity_mapping='auto', activity_signal_settings=None):
    from .io_helpers import build_baseraw_from_dataframe
    from .gt3x_loader import _EpochMeanAccumulator, _MadAccumulator, _StreamingVmLowPass, _StreamingCounts30
    settings = normalize_activity_signal_settings({**(activity_signal_settings or {}), 'epoch_seconds': epoch_seconds}, activity_mapping)
    config = settings['raw_signal']
    suffix = str(file_path).lower().removesuffix('.gz')
    if len(records)<2 or not {'time','x','y','z'}.issubset(records.dtype.names or ()):
        raise ValueError('ActiPy decoder did not return timestamped XYZ samples.')
    rate=float(info.get('SampleRate') or 0)
    if not np.isfinite(rate) or rate<=0 or rate*epoch_seconds<1:
        raise ValueError('ActiPy did not report a compatible native sampling rate.')
    def timestamp_seconds(chunk):
        if chunk['time'].dtype.kind != 'M':
            raise ValueError('Unexpected ActiPy timestamp dtype; verify the pinned decoder version.')
        ns=chunk['time'].astype('datetime64[ns]').astype(np.int64)
        if (ns==np.iinfo(np.int64).min).any(): raise ValueError('Invalid raw timestamps.')
        return ns/1e9
    # Guard a corrupt recording from constructing a huge regularized timeline.
    endpoints=timestamp_seconds(records[[0,len(records)-1]])
    max_epochs=int(os.getenv('ACTILAB_MAX_EPOCHS','5000000'))
    if endpoints[1]<=endpoints[0] or (endpoints[1]-endpoints[0])/epoch_seconds>max_epochs:
        raise ValueError('Recording timestamps are invalid or exceed the configured epoch limit.')
    metric = 'accelerometer' if activity_mapping == 'auto' else activity_mapping
    if metric == 'original':
        if not suffix.endswith('.gt3x') or abs(rate-30)>1e-6:
            raise ValueError('Original ActiGraph-style counts require a 30 Hz GT3X recording. Choose a raw-derived activity mapping.')
        if config['enabled']:
            raise ValueError('Custom filtering cannot be applied to ActiGraph counts.')
    nonwear = raw_nonwear_detector(settings)
    def runs():
        previous=None
        for pos in range(0,len(records),100000):
            chunk=records[pos:pos+100000]
            axes=np.column_stack([chunk[c] for c in ('x','y','z')]).astype(float)
            times=timestamp_seconds(chunk)
            if (previous is not None and times[0]<=previous) or (np.diff(times)<=0).any():
                raise ValueError('Non-increasing raw timestamps; inspect the source recording before analysis.')
            previous=times[-1]
            valid=np.isfinite(axes).all(axis=1)
            edges=np.flatnonzero((np.abs(np.diff(times)-1/rate) > .51/rate) | (~valid[1:]) | (~valid[:-1]))+1
            for a in np.split(np.arange(len(chunk)),edges):
                if len(a) and valid[a[0]]:
                    yield axes[a],float(times[a[0]])
    threshold = settings['threshold_mg']
    if metric in {'zcm','tat'} and settings['threshold_method']=='adaptive':
        moments=StreamingMoments(); processor=RawSignalProcessor(config) if config['enabled'] else None
        for axes,start in runs():
            signal=processor.apply(axes,start,rate) if processor else (np.linalg.norm(axes,axis=1)-1)*1000
            moments.add(np.abs(signal))
        threshold=moments.standard_deviation()
        if not np.isfinite(threshold): raise ValueError('No finite samples for adaptive threshold.')
    mean=_EpochMeanAccumulator(epoch_seconds,'activity'); mad=_MadAccumulator(epoch_seconds)
    counts=_StreamingCounts30(epoch_seconds,rate) if metric=='original' else None
    pim=EpochPIMAccumulator(epoch_seconds); zcm=EpochZCMAccumulator(epoch_seconds,threshold or 0); tat=EpochTATAccumulator(epoch_seconds,threshold or 0)
    processor=RawSignalProcessor(config) if config['enabled'] else None
    vm_filter=_StreamingVmLowPass(rate)
    for axes,start in runs():
        nonwear.add(axes,start,rate)
        if counts is not None:
            counts.add(axes,start); continue
        vm=np.linalg.norm(axes,axis=1)
        if processor: signal=processor.apply(axes,start,rate); vm=signal/1000
        else:
            if metric=='accelerometer': vm=vm_filter.apply(vm,start)
            signal=(vm-1)*1000
        if metric=='mad': mad.add(vm,start,rate)
        elif metric=='pim': pim.add(np.abs(signal),start,rate)
        elif metric=='zcm': zcm.add(np.abs(signal),start,rate)
        elif metric=='tat': tat.add(np.abs(signal),start,rate)
        else: mean.add(signal if processor else np.maximum(signal,0),start,rate)
    accumulator={'original':counts,'mad':mad,'pim':pim,'zcm':zcm,'tat':tat}.get(metric,mean)
    activity=accumulator.series()
    if config['enabled'] and metric not in {'zcm','tat'}: activity=activity*output_unit_factor(config)
    if len(activity)<2: raise ValueError('Not enough recorded epochs after ActiPy ingestion.')
    output=pd.DataFrame({'activity':activity})
    for column,target in [('light','light__LIGHT'),('temperature','temperature')]:
        if column not in records.dtype.names: continue
        sums={}; counts_sensor={}
        for pos in range(0,len(records),100000):
            chunk=records[pos:pos+100000]
            v=chunk[column].astype(float);t=timestamp_seconds(chunk)
            valid=np.isfinite(v)
            k=np.floor(t[valid]/epoch_seconds).astype(np.int64)*epoch_seconds
            unique,inverse=np.unique(k,return_inverse=True)
            totals=np.bincount(inverse,weights=v[valid]);n=np.bincount(inverse)
            for key,total,num in zip(unique,totals,n):
                sums[key]=sums.get(key,0)+total;counts_sensor[key]=counts_sensor.get(key,0)+num
        if sums:
            keys=sorted(sums)
            sensor=pd.Series([sums[k]/counts_sensor[k] for k in keys],index=pd.to_datetime(keys,unit='s'))
            output[target]=sensor.reindex(output.index)
    raw=build_baseraw_from_dataframe(output,name=Path(file_path).name,uuid='actipy-native')
    raw.format='ActiPy native raw recording'
    raw._ui_nonwear_summary=nonwear.finish(); raw._ui_nonwear_intervals=raw._ui_nonwear_summary['nonwear_intervals']
    raw._ui_source_format='actipy_native'
    raw.metadata.update({'sample_rate_hz':rate,'actipy_version':'3.6.1','actipy_read_errors':int(info.get('ReadErrors') or 0),'native_reader':'actipy_java_disk_backed'})
    units={'original':'counts','pim':'mg·s/epoch','zcm':'crossings/epoch','tat':'s/epoch'}.get(metric,'mg')
    if config['enabled']: units=raw_signal_units(config,metric)
    return attach_mapping_metadata(raw,mapping_metadata(activity_mapping,metric,source='actipy_raw_axes',units=units,epoch_seconds=epoch_seconds,
        threshold_method=settings['threshold_method'],threshold_mg=threshold,raw_signal=config,custom_raw_processing=config['enabled'],
        native_sample_rate_hz=rate, note='ActiPy device decoding; ActiLab epoch reduction. Disk-backed Java decoder; no extra gravity calibration, timestamp correction, resampling or ActiPy nonwear removal.'))

load_cwa=load_raw_device
