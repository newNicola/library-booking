import request from './request'

export const userLogin = (userId, password) =>
  request.post('/user/login', { user_id: userId, password })

export const userLoginCaptchaRefresh = (attemptId) =>
  request.post('/user/login/captcha/refresh', { attempt_id: attemptId })

export const userLoginPassword = (attemptId, captcha) =>
  request.post('/user/login/password', { attempt_id: attemptId, captcha })

export const userLoginSmsSend = (attemptId, captcha) =>
  request.post('/user/login/sms/send', { attempt_id: attemptId, captcha })

export const userLoginSms = (attemptId, code) =>
  request.post('/user/login/sms', { attempt_id: attemptId, code })

export const userLoginQrStart = () =>
  request.post('/user/login/qr/start', {})

export const userLoginQrStatus = (attemptId) =>
  request.get('/user/login/qr/status', { params: { attempt_id: attemptId } })

export const userLoginQrRefresh = (attemptId) =>
  request.post('/user/login/qr/refresh', { attempt_id: attemptId })

export const userLoginQrUserId = (attemptId, userId) =>
  request.post('/user/login/qr/user-id', { attempt_id: attemptId, user_id: userId })

export const userLoginQrMfaSmsSend = (attemptId) =>
  request.post('/user/login/qr/mfa/sms/send', { attempt_id: attemptId })

export const userLoginQrMfaSmsVerify = (attemptId, code) =>
  request.post('/user/login/qr/mfa/sms/verify', { attempt_id: attemptId, code })

export const getSession = () => request.get('/user/session')

export const userLogout = () => request.post('/user/logout')

export const getFloors = () => request.get('/seats/floors')

export const getSubFloors = (placeWid, date) =>
  request.get('/seats/sub-floors', { params: { place_wid: placeWid, date } })

export const getSeats = (params) => request.get('/seats', { params })

export const bookSeat = (data) => request.post('/seats/book', data)

export const getRecords = (date, page = 1) =>
  request.get('/seats/records', { params: { date, page } })

export const cancelBooking = (data) => request.post('/seats/cancel', data)

export const getViolations = () => request.get('/seats/violations')
