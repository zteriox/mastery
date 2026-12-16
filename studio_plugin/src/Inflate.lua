--!strict
-- zlib / raw DEFLATE decoder (RFC 1950 / 1951) and base64 decoding, for Blender's compressed animations.
-- Written for Mastery after zlib's puff.c (Mark Adler): one bit at a time, canonical Huffman tables.

local Inflate = {}

local LBASE = { 3, 4, 5, 6, 7, 8, 9, 10, 11, 13, 15, 17, 19, 23, 27, 31, 35, 43, 51, 59, 67, 83, 99, 115, 131, 163, 195, 227, 258 }
local LEXT = { 0, 0, 0, 0, 0, 0, 0, 0, 1, 1, 1, 1, 2, 2, 2, 2, 3, 3, 3, 3, 4, 4, 4, 4, 5, 5, 5, 5, 0 }
local DBASE = { 1, 2, 3, 4, 5, 7, 9, 13, 17, 25, 33, 49, 65, 97, 129, 193, 257, 385, 513, 769, 1025, 1537, 2049, 3073,
	4097, 6145, 8193, 12289, 16385, 24577 }
local DEXT = { 0, 0, 0, 0, 1, 1, 2, 2, 3, 3, 4, 4, 5, 5, 6, 6, 7, 7, 8, 8, 9, 9, 10, 10, 11, 11, 12, 12, 13, 13 }
local CLORDER = { 16, 17, 18, 0, 8, 7, 9, 6, 10, 5, 11, 4, 12, 3, 13, 2, 14, 1, 15 }

type Huff = { counts: { [number]: number }, symbols: { [number]: number } }

local function build(lengths: { [number]: number }, n: number): Huff
	local counts = {}
	for i = 0, 15 do
		counts[i] = 0
	end
	for i = 0, n - 1 do
		local l = lengths[i] or 0
		counts[l] += 1
	end
	counts[0] = 0
	local offs = {}
	local sum = 0
	for i = 0, 15 do
		offs[i] = sum
		sum += counts[i]
	end
	local symbols = {}
	for i = 0, n - 1 do
		local l = lengths[i] or 0
		if l ~= 0 then
			symbols[offs[l]] = i
			offs[l] += 1
		end
	end
	return { counts = counts, symbols = symbols }
end

local FIXED_L: Huff, FIXED_D: Huff
do
	local l = {}
	for i = 0, 143 do l[i] = 8 end
	for i = 144, 255 do l[i] = 9 end
	for i = 256, 279 do l[i] = 7 end
	for i = 280, 287 do l[i] = 8 end
	FIXED_L = build(l, 288)
	local d = {}
	for i = 0, 29 do d[i] = 5 end
	FIXED_D = build(d, 30)
end

function Inflate.raw(src: string, start: number?): string
	local pos = start or 1
	local bitBuf, bitCnt = 0, 0
	local cap = math.max(1024, #src * 4)
	local out = buffer.create(cap)
	local outLen = 0

	local function bits(n: number): number
		while bitCnt < n do
			local b = string.byte(src, pos)
			if b == nil then
				error("inflate: data ends early")
			end
			pos += 1
			bitBuf += b * 2 ^ bitCnt
			bitCnt += 8
		end
		local p = 2 ^ n
		local v = bitBuf % p
		bitBuf = (bitBuf - v) / p
		bitCnt -= n
		return v
	end

	local function put(byte: number)
		if outLen >= cap then
			local bigger = buffer.create(cap * 2)
			buffer.copy(bigger, 0, out, 0, outLen)
			out, cap = bigger, cap * 2
		end
		buffer.writeu8(out, outLen, byte)
		outLen += 1
	end

	local function decode(h: Huff): number
		local code, first, index = 0, 0, 0
		local counts = h.counts
		for len = 1, 15 do
			code += bits(1)
			local count = counts[len]
			if code - count < first then
				return h.symbols[index + (code - first)]
			end
			index += count
			first = (first + count) * 2
			code *= 2
		end
		error("inflate: bad code")
	end

	local function codes(lt: Huff, dt: Huff)
		while true do
			local sym = decode(lt)
			if sym < 256 then
				put(sym)
			elseif sym == 256 then
				return
			else
				sym -= 257
				if sym >= 29 then
					error("inflate: bad length")
				end
				local len = LBASE[sym + 1] + bits(LEXT[sym + 1])
				local ds = decode(dt)
				if ds >= 30 then
					error("inflate: bad distance")
				end
				local dist = DBASE[ds + 1] + bits(DEXT[ds + 1])
				if dist > outLen then
					error("inflate: distance too far")
				end
				for _ = 1, len do
					put(buffer.readu8(out, outLen - dist))
				end
			end
		end
	end

	local last = 0
	repeat
		last = bits(1)
		local kind = bits(2)
		if kind == 0 then
			bitBuf, bitCnt = 0, 0
			local lo, hi, nlo, nhi = string.byte(src, pos, pos + 3)
			if nhi == nil then
				error("inflate: stored block ends early")
			end
			local len = lo + hi * 256
			pos += 4
			for i = 0, len - 1 do
				put(string.byte(src, pos + i))
			end
			pos += len
		elseif kind == 1 then
			codes(FIXED_L, FIXED_D)
		elseif kind == 2 then
			local nlen = bits(5) + 257
			local ndist = bits(5) + 1
			local ncode = bits(4) + 4
			local lengths = {}
			for i = 0, 18 do lengths[i] = 0 end
			for i = 1, ncode do
				lengths[CLORDER[i]] = bits(3)
			end
			local lencode = build(lengths, 19)
			local all = {}
			local index = 0
			while index < nlen + ndist do
				local sym = decode(lencode)
				if sym < 16 then
					all[index] = sym
					index += 1
				else
					local len, rep = 0, 0
					if sym == 16 then
						if index == 0 then
							error("inflate: repeat with no length")
						end
						len = all[index - 1]
						rep = 3 + bits(2)
					elseif sym == 17 then
						rep = 3 + bits(3)
					else
						rep = 11 + bits(7)
					end
					for _ = 1, rep do
						all[index] = len
						index += 1
					end
				end
			end
			local ll, dl = {}, {}
			for i = 0, nlen - 1 do ll[i] = all[i] end
			for i = 0, ndist - 1 do dl[i] = all[nlen + i] end
			codes(build(ll, nlen), build(dl, ndist))
		else
			error("inflate: bad block type")
		end
	until last == 1
	return buffer.readstring(out, 0, outLen)
end

function Inflate.zlib(src: string): string
	local cmf, flg = string.byte(src, 1, 2)
	if cmf == nil or flg == nil or cmf % 16 ~= 8 or (cmf * 256 + flg) % 31 ~= 0 then
		error("inflate: not zlib data")
	end
	return Inflate.raw(src, 3)
end

local B64 = {}
do
	local alphabet = "ABCDEFGHIJKLMNOPQRSTUVWXYZabcdefghijklmnopqrstuvwxyz0123456789+/"
	for i = 1, 64 do
		B64[string.byte(alphabet, i)] = i - 1
	end
	B64[string.byte("-")] = 62 -- url-safe
	B64[string.byte("_")] = 63
end

function Inflate.base64(text: string): string
	local out = buffer.create(math.floor(#text * 3 / 4) + 3)
	local n, acc, have = 0, 0, 0
	for i = 1, #text do
		local v = B64[string.byte(text, i)]
		if v ~= nil then
			acc = acc * 64 + v
			have += 6
			if have >= 8 then
				have -= 8
				local p = 2 ^ have
				local byte = math.floor(acc / p)
				acc -= byte * p
				buffer.writeu8(out, n, byte)
				n += 1
			end
		end
	end
	return buffer.readstring(out, 0, n)
end

return Inflate
