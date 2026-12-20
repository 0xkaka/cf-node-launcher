// Minimal zero-dependency ISO/IEC 18004 QR Code (ECC Level L, Versions 1-14, Byte mode) SVG generator.
(function (global) {
  'use strict';

  const EXP = new Uint8Array(512);
  const LOG = new Uint8Array(256);
  let x = 1;
  for (let i = 0; i < 255; i++) {
    EXP[i] = x;
    LOG[x] = i;
    x <<= 1;
    if (x & 0x100) x ^= 0x11d;
  }
  for (let i = 255; i < 512; i++) EXP[i] = EXP[i - 255];

  function gfMul(a, b) {
    if (a === 0 || b === 0) return 0;
    return EXP[LOG[a] + LOG[b]];
  }

  function rsGenerator(degree) {
    let poly = [1];
    for (let i = 0; i < degree; i++) {
      const next = new Array(poly.length + 1).fill(0);
      for (let j = 0; j < poly.length; j++) {
        next[j] ^= poly[j];
        next[j + 1] ^= gfMul(poly[j], EXP[i]);
      }
      poly = next;
    }
    return poly;
  }

  function rsCompute(data, ecCount) {
    const gen = rsGenerator(ecCount);
    const rem = new Uint8Array(ecCount);
    for (let i = 0; i < data.length; i++) {
      const factor = data[i] ^ rem[0];
      for (let j = 0; j < ecCount - 1; j++) rem[j] = rem[j + 1];
      rem[ecCount - 1] = 0;
      if (factor !== 0) {
        for (let j = 0; j < ecCount; j++) {
          rem[j] ^= gfMul(gen[j + 1], factor);
        }
      }
    }
    return rem;
  }

  // [version, [[count, totalCodewords, dataCodewords], ...], alignmentPositions]
  const VERSIONS = [
    null,
    [1, [[1, 26, 19]], []],
    [2, [[1, 44, 34]], [6, 18]],
    [3, [[1, 70, 55]], [6, 22]],
    [4, [[1, 100, 80]], [6, 26]],
    [5, [[1, 134, 108]], [6, 30]],
    [6, [[2, 86, 68]], [6, 34]],
    [7, [[2, 98, 78]], [6, 22, 38]],
    [8, [[2, 121, 97]], [6, 24, 42]],
    [9, [[2, 146, 116]], [6, 26, 46]],
    [10, [[2, 86, 68], [2, 87, 69]], [6, 28, 50]],
    [11, [[4, 101, 81]], [6, 30, 54]],
    [12, [[2, 116, 92], [2, 117, 93]], [6, 32, 58]],
    [13, [[4, 133, 107]], [6, 34, 62]],
    [14, [[3, 145, 115], [1, 146, 116]], [6, 26, 46, 66]],
  ];

  function totalDataBytes(verInfo) {
    return verInfo[1].reduce((acc, g) => acc + g[0] * g[2], 0);
  }

  function pickVersion(byteLen) {
    for (let v = 1; v < VERSIONS.length; v++) {
      const cap = totalDataBytes(VERSIONS[v]);
      const headerBits = 4 + (v <= 9 ? 8 : 16);
      if (Math.ceil((headerBits + byteLen * 8) / 8) <= cap) return v;
    }
    throw new Error('二维码内容过长');
  }

  function encodeData(bytes, version) {
    const verInfo = VERSIONS[version];
    const cap = totalDataBytes(verInfo);
    const bits = [];
    const pushBits = (val, len) => {
      for (let i = len - 1; i >= 0; i--) bits.push((val >>> i) & 1);
    };
    pushBits(0b0100, 4); // Byte mode
    pushBits(bytes.length, version <= 9 ? 8 : 16);
    for (let i = 0; i < bytes.length; i++) pushBits(bytes[i], 8);
    const maxBits = cap * 8;
    const termLen = Math.min(4, maxBits - bits.length);
    pushBits(0, termLen);
    while (bits.length % 8 !== 0) bits.push(0);
    const pad = [0xec, 0x11];
    let pi = 0;
    while (bits.length < maxBits) {
      pushBits(pad[pi++ & 1], 8);
    }
    const codewords = new Uint8Array(cap);
    for (let i = 0; i < cap; i++) {
      let b = 0;
      for (let j = 0; j < 8; j++) b = (b << 1) | bits[i * 8 + j];
      codewords[i] = b;
    }

    const dataBlocks = [];
    const ecBlocks = [];
    let offset = 0;
    let maxDataLen = 0;
    let maxEcLen = 0;
    for (const [count, total, dataLen] of verInfo[1]) {
      const ecLen = total - dataLen;
      if (dataLen > maxDataLen) maxDataLen = dataLen;
      if (ecLen > maxEcLen) maxEcLen = ecLen;
      for (let c = 0; c < count; c++) {
        const blk = codewords.slice(offset, offset + dataLen);
        offset += dataLen;
        dataBlocks.push(blk);
        ecBlocks.push(rsCompute(blk, ecLen));
      }
    }

    const interleaved = [];
    for (let i = 0; i < maxDataLen; i++) {
      for (const blk of dataBlocks) if (i < blk.length) interleaved.push(blk[i]);
    }
    for (let i = 0; i < maxEcLen; i++) {
      for (const blk of ecBlocks) if (i < blk.length) interleaved.push(blk[i]);
    }
    return interleaved;
  }

  function makeMatrix(version, codewords) {
    const size = version * 4 + 17;
    const grid = Array.from({ length: size }, () => new Int8Array(size));
    const isFunc = Array.from({ length: size }, () => new Uint8Array(size));

    const setFunc = (r, c, dark) => {
      if (r < 0 || r >= size || c < 0 || c >= size) return;
      grid[r][c] = dark ? 1 : 0;
      isFunc[r][c] = 1;
    };

    const drawFinder = (r0, c0) => {
      for (let dr = -1; dr <= 7; dr++) {
        for (let dc = -1; dc <= 7; dc++) {
          const r = r0 + dr;
          const c = c0 + dc;
          if (r < 0 || r >= size || c < 0 || c >= size) continue;
          const inOuter = dr >= 0 && dr <= 6 && dc >= 0 && dc <= 6;
          const border = dr === 0 || dr === 6 || dc === 0 || dc === 6;
          const center = dr >= 2 && dr <= 4 && dc >= 2 && dc <= 4;
          setFunc(r, c, inOuter && (border || center));
        }
      }
    };

    drawFinder(0, 0);
    drawFinder(0, size - 7);
    drawFinder(size - 7, 0);

    // Alignment patterns
    const pos = VERSIONS[version][2];
    for (const r of pos) {
      for (const c of pos) {
        if (isFunc[r][c]) continue;
        for (let dr = -2; dr <= 2; dr++) {
          for (let dc = -2; dc <= 2; dc++) {
            const dark = Math.max(Math.abs(dr), Math.abs(dc)) !== 1;
            setFunc(r + dr, c + dc, dark);
          }
        }
      }
    }

    // Timing patterns
    for (let i = 8; i < size - 8; i++) {
      setFunc(6, i, i % 2 === 0);
      setFunc(i, 6, i % 2 === 0);
    }

    // Dark module & reserve format info
    setFunc(size - 8, 8, true);
    for (let i = 0; i < 9; i++) {
      if (i !== 6) {
        setFunc(8, i, false);
        setFunc(i, 8, false);
      }
    }
    for (let i = 0; i < 8; i++) {
      setFunc(8, size - 1 - i, false);
      if (i < 7) setFunc(size - 1 - i, 8, false);
    }

    // Version info for >= 7
    if (version >= 7) {
      let rem = version;
      for (let i = 0; i < 12; i++) rem = (rem << 1) ^ ((rem >>> 11) * 0x1f25);
      const bits = (version << 12) | rem;
      for (let i = 0; i < 18; i++) {
        const bit = ((bits >>> i) & 1) === 1;
        const a = size - 11 + (i % 3);
        const b = Math.floor(i / 3);
        setFunc(a, b, bit);
        setFunc(b, a, bit);
      }
    }

    // Place data bits + apply mask 0 ((r + c) % 2 === 0)
    let bitIdx = 0;
    const totalBits = codewords.length * 8;
    let upward = true;
    for (let right = size - 1; right >= 1; right -= 2) {
      if (right === 6) right = 5;
      for (let vert = 0; vert < size; vert++) {
        const r = upward ? size - 1 - vert : vert;
        for (let j = 0; j < 2; j++) {
          const c = right - j;
          if (isFunc[r][c]) continue;
          let bit = false;
          if (bitIdx < totalBits) {
            bit = ((codewords[bitIdx >>> 3] >>> (7 - (bitIdx & 7))) & 1) === 1;
            bitIdx++;
          }
          if ((r + c) % 2 === 0) bit = !bit;
          grid[r][c] = bit ? 1 : 0;
        }
      }
      upward = !upward;
    }

    // Write Format Info for ECC L (01) + Mask 0 (000) -> data = 0b01000 = 8
    const fmtData = (0b01 << 3) | 0;
    let rem = fmtData;
    for (let i = 0; i < 10; i++) rem = (rem << 1) ^ ((rem >>> 9) * 0x537);
    const fmtBits = ((fmtData << 10) | rem) ^ 0x5412;

    for (let i = 0; i <= 5; i++) grid[i][8] = (fmtBits >>> i) & 1;
    grid[7][8] = (fmtBits >>> 6) & 1;
    grid[8][8] = (fmtBits >>> 7) & 1;
    grid[8][7] = (fmtBits >>> 8) & 1;
    for (let i = 9; i < 15; i++) grid[8][14 - i] = (fmtBits >>> i) & 1;

    for (let i = 0; i < 8; i++) grid[8][size - 1 - i] = (fmtBits >>> i) & 1;
    for (let i = 8; i < 15; i++) grid[size - 15 + i][8] = (fmtBits >>> i) & 1;

    return grid;
  }

  function toSvg(text, pixelSize) {
    const bytes = new TextEncoder().encode(String(text));
    const version = pickVersion(bytes.length);
    const codewords = encodeData(bytes, version);
    const matrix = makeMatrix(version, codewords);
    const n = matrix.length;
    const quiet = 3;
    const total = n + quiet * 2;
    const dim = pixelSize || 220;
    const paths = [];
    for (let r = 0; r < n; r++) {
      for (let c = 0; c < n; c++) {
        if (matrix[r][c]) {
          paths.push(`M${c + quiet},${r + quiet}h1v1h-1z`);
        }
      }
    }
    return `<svg xmlns="http://www.w3.org/2000/svg" viewBox="0 0 ${total} ${total}" width="${dim}" height="${dim}" shape-rendering="crispEdges"><rect width="${total}" height="${total}" fill="#ffffff"/><path d="${paths.join('')}" fill="#090d16"/></svg>`;
  }

  global.LauncherQR = { toSvg };
})(window);
