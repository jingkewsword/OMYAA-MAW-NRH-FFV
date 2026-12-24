//! Offline experiment for the two MAW cache readers. Takes immutable bytes
//! plus the offset already checked by MAW, without copying a layer in Python.
use pyo3::{exceptions::PyValueError, prelude::*, types::PyBytes};

fn layer(data: &[u8], offset: usize, count: usize, channels: usize) -> PyResult<&[u8]> {
    if !(1..=255).contains(&channels) {
        return Err(PyValueError::new_err("expected 1 to 255 channels"));
    }
    count
        .checked_mul(4 * channels)
        .and_then(|size| offset.checked_add(size))
        .and_then(|end| data.get(offset..end))
        .ok_or_else(|| PyValueError::new_err("invalid layer bounds"))
}

fn quantize(x: i16) -> u8 {
    // Nearest integer with ties to even, then reinterpret signed bytes.
    let scaled = i32::from(x) * 127;
    ((scaled + 16383 + ((scaled >> 15) & 1)) >> 15) as u8
}

#[pyfunction]
fn wave<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyBytes>,
    offset: usize,
    count: usize,
    channels: usize,
) -> PyResult<Bound<'py, PyBytes>> {
    let bytes = layer(data.as_bytes(), offset, count, channels)?;
    PyBytes::new_with(py, count * 2, |out| {
        py.detach(|| {
            for (row, dst) in bytes
                .chunks_exact(4 * channels)
                .zip(out.chunks_exact_mut(2))
            {
                let (mut high, mut low) = (i16::MIN, i16::MAX);
                for b in row.chunks_exact(4) {
                    high = high.max(i16::from_le_bytes([b[0], b[1]]));
                    low = low.min(i16::from_le_bytes([b[2], b[3]]));
                }
                dst[0] = quantize(low);
                dst[1] = quantize(high);
            }
        });
        Ok(())
    })
}

type Levels = (usize, f64, f64, f64, f64);

#[pyfunction]
fn levels(
    py: Python<'_>,
    data: &Bound<'_, PyBytes>,
    offset: usize,
    count: usize,
    channels: usize,
) -> PyResult<Option<Levels>> {
    let bytes = layer(data.as_bytes(), offset, count, channels)?;
    Ok(py.detach(|| {
        let mut values = Vec::with_capacity(count);
        let mut has_negative_zero = false;
        let (mut sum, mut squares, mut peak) = (0.0, 0.0, f64::NEG_INFINITY);
        for row in bytes.chunks_exact(4 * channels) {
            let mut best = f64::NEG_INFINITY;
            for b in row.chunks_exact(4) {
                let x = f32::from_le_bytes([b[0], b[1], b[2], b[3]]) as f64;
                if x.is_finite() && x > best {
                    best = x;
                }
            }
            if best.is_finite() {
                sum += best;
                squares += best * best;
                if best >= peak {
                    peak = best
                }
                has_negative_zero |= best.to_bits() == (-0.0f64).to_bits();
                values.push(best);
            }
        }
        let len = values.len();
        if len == 0 {
            return None;
        }
        let n = len as f64;
        let rank = (0.95 * n).ceil() as usize - 1;
        // Python's stable sort treats the two signed zeros as equal.
        // Preserve the sign of the original value at this rank.
        let p95 = if has_negative_zero {
            values.sort_by(|a, b| a.partial_cmp(b).expect("finite values"));
            values[rank]
        } else {
            *values.select_nth_unstable_by(rank, f64::total_cmp).1
        };
        Some((len, peak, sum / n, (squares / n).sqrt(), p95))
    }))
}

#[pyfunction]
fn spectral<'py>(
    py: Python<'py>,
    data: &Bound<'py, PyBytes>,
    offset: usize,
    count: usize,
    channels: usize,
) -> PyResult<Bound<'py, PyBytes>> {
    let bytes = layer(data.as_bytes(), offset, count, channels)?;
    PyBytes::new_with(py, count * 4, |out| {
        py.detach(|| {
            for (row, dst) in bytes
                .chunks_exact(4 * channels)
                .zip(out.chunks_exact_mut(4))
            {
                // MAW displays channel zero. Bits 29..31 are flags.
                let x = u32::from_le_bytes([row[0], row[1], row[2], row[3]]);
                dst.copy_from_slice(&((x & 0x7fff) | ((x << 1) & 0x3fff0000)).to_le_bytes());
            }
        });
        Ok(())
    })
}

#[pymodule]
fn peak_read_lab(module: &Bound<'_, PyModule>) -> PyResult<()> {
    module.add_function(wrap_pyfunction!(wave, module)?)?;
    module.add_function(wrap_pyfunction!(levels, module)?)?;
    module.add_function(wrap_pyfunction!(spectral, module)?)?;
    Ok(())
}
